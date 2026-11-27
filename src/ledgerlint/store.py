"""Append-only DuckDB snapshots and deterministic comparisons of rule findings."""

import datetime as dt
import hashlib
import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import duckdb

from ledgerlint import __version__
from ledgerlint.models import Finding, Voucher
from ledgerlint.rules.engine import RulePack

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id VARCHAR PRIMARY KEY,
    created_at TIMESTAMP NOT NULL,
    input_hash VARCHAR NOT NULL,
    rulepack_hash VARCHAR NOT NULL,
    rulepack_version BIGINT NOT NULL,
    params_json VARCHAR NOT NULL,
    tool_version VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS findings (
    run_id VARCHAR NOT NULL REFERENCES runs (run_id),
    finding_index BIGINT NOT NULL,
    voucher_id VARCHAR NOT NULL,
    rule_id VARCHAR NOT NULL,
    error_code VARCHAR NOT NULL,
    severity VARCHAR NOT NULL CHECK (severity IN ('error', 'warn')),
    message VARCHAR NOT NULL,
    evidence_json VARCHAR NOT NULL,
    PRIMARY KEY (run_id, finding_index)
);
"""

_FindingKey = tuple[str, str, str]
_FindingValue = tuple[str, str, str]
_FindingMultiset = dict[_FindingValue, list[Finding]]


@dataclass(frozen=True, slots=True)
class RunSnapshot:
    """Metadata for one run, including the canonical effective rule pack."""

    run_id: str
    created_at: dt.datetime
    input_hash: str
    rulepack_hash: str
    rulepack_version: int
    params_json: str
    tool_version: str


@dataclass(frozen=True, slots=True)
class SeverityChange:
    """A matched finding before and after a severity change."""

    before: Finding
    after: Finding


@dataclass(frozen=True, slots=True)
class DetailsChange:
    """A matched finding with changed message or evidence but unchanged severity."""

    before: Finding
    after: Finding


@dataclass(frozen=True, slots=True)
class RunDiff:
    """Changes from the first run to the second, independent of storage order."""

    added: tuple[Finding, ...]
    removed: tuple[Finding, ...]
    changed_severity: tuple[SeverityChange, ...]
    changed_details: tuple[DetailsChange, ...]
    input_changed: bool
    rulepack_changed: bool
    changed_rule_ids: tuple[str, ...]


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(canonical: str) -> str:
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def hash_vouchers(vouchers: Iterable[Voucher]) -> str:
    """Hash the canonical JSON array of vouchers in their supplied order."""
    return _sha256(_canonical_json([v.model_dump(mode="json") for v in vouchers]))


def _encode_evidence(finding: Finding) -> str:
    evidence = _canonical_json(finding.evidence)
    if json.loads(evidence) != finding.evidence:
        raise ValueError("Finding evidence must round-trip as JSON values")
    return evidence


def _finding_sort_key(finding: Finding) -> _FindingValue:
    return _canonical_json(finding.evidence), finding.message, finding.severity


def _group_findings(findings: Iterable[Finding]) -> dict[_FindingKey, _FindingMultiset]:
    groups: dict[_FindingKey, _FindingMultiset] = {}
    for finding in findings:
        key = (finding.voucher_id, finding.rule_id, finding.error_code)
        values = groups.setdefault(key, {})
        values.setdefault(_finding_sort_key(finding), []).append(finding)
    return groups


def _cancel_exact_matches(
    before: _FindingMultiset, after: _FindingMultiset
) -> tuple[list[Finding], list[Finding]]:
    old_remaining: list[Finding] = []
    new_remaining: list[Finding] = []
    # Cancel one copy per exact match, visiting values in leftover pairing order.
    for value in sorted(before.keys() | after.keys()):
        old_copies = before.get(value, [])
        new_copies = after.get(value, [])
        old_remaining.extend(old_copies[len(new_copies) :])
        new_remaining.extend(new_copies[len(old_copies) :])
    return old_remaining, new_remaining


def _changed_rules(before: RunSnapshot, after: RunSnapshot) -> tuple[str, ...]:
    old = {rule["id"]: rule for rule in json.loads(before.params_json)["rules"]}
    new = {rule["id"]: rule for rule in json.loads(after.params_json)["rules"]}
    return tuple(
        sorted(key for key in old.keys() | new.keys() if old.get(key) != new.get(key))
    )


class SnapshotStore:
    """Save and compare runs in a configurable local DuckDB file."""

    def __init__(self, path: str | Path) -> None:
        """Open or initialize the store at a filesystem path."""
        self._path = Path(path).resolve()
        with self._transaction() as con:
            con.execute(_SCHEMA)

    @contextmanager
    def _transaction(self) -> Iterator[duckdb.DuckDBPyConnection]:
        # Closing the connection rolls back any uncommitted transaction.
        with duckdb.connect(str(self._path)) as con:
            con.begin()
            yield con
            con.commit()

    def append_run(
        self, vouchers: Iterable[Voucher], pack: RulePack, findings: Iterable[Finding]
    ) -> RunSnapshot:
        """Atomically save one run and its secret-free, JSON-compatible findings."""
        params_json = _canonical_json(pack.model_dump(mode="json"))
        run = RunSnapshot(
            run_id=uuid4().hex,
            created_at=dt.datetime.now(dt.UTC),
            input_hash=hash_vouchers(vouchers),
            rulepack_hash=_sha256(params_json),
            rulepack_version=pack.version,
            params_json=params_json,
            tool_version=__version__,
        )
        with self._transaction() as con:
            con.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    run.run_id,
                    run.created_at.replace(tzinfo=None),
                    run.input_hash,
                    run.rulepack_hash,
                    run.rulepack_version,
                    run.params_json,
                    run.tool_version,
                ],
            )
            rows = [
                (
                    run.run_id,
                    index,
                    finding.voucher_id,
                    finding.rule_id,
                    finding.error_code,
                    finding.severity,
                    finding.message,
                    _encode_evidence(finding),
                )
                for index, finding in enumerate(findings)
            ]
            if rows:
                con.executemany(
                    "INSERT INTO findings VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows
                )
        return run

    @staticmethod
    def _read_run(con: duckdb.DuckDBPyConnection, run_id: str) -> RunSnapshot:
        row = con.execute(
            """
            SELECT run_id, created_at, input_hash, rulepack_hash, rulepack_version,
                   params_json, tool_version
            FROM runs WHERE run_id = ?
            """,
            [run_id],
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown run_id: {run_id!r}")
        return RunSnapshot(row[0], row[1].replace(tzinfo=dt.UTC), *row[2:])

    @staticmethod
    def _read_findings(con: duckdb.DuckDBPyConnection, run_id: str) -> list[Finding]:
        rows = con.execute(
            """
            SELECT voucher_id, rule_id, error_code, severity, message, evidence_json
            FROM findings WHERE run_id = ? ORDER BY finding_index
            """,
            [run_id],
        ).fetchall()
        return [
            Finding(
                voucher_id=voucher_id,
                rule_id=rule_id,
                error_code=error_code,
                severity=severity,
                message=message,
                evidence=json.loads(evidence_json),
            )
            for voucher_id, rule_id, error_code, severity, message, evidence_json in rows
        ]

    def get_run(self, run_id: str) -> RunSnapshot:
        """Return the stored run metadata, or raise KeyError for an unknown ID."""
        with self._transaction() as con:
            return self._read_run(con, run_id)

    def get_findings(self, run_id: str) -> list[Finding]:
        """Return independent findings in append order, or raise KeyError."""
        with self._transaction() as con:
            self._read_run(con, run_id)
            return self._read_findings(con, run_id)

    def diff(self, run_a: str, run_b: str) -> RunDiff:
        """Compare two saved runs from A (before) to B (after)."""
        with self._transaction() as con:
            before, after = self._read_run(con, run_a), self._read_run(con, run_b)
            old = _group_findings(self._read_findings(con, run_a))
            new = _group_findings(self._read_findings(con, run_b))

        added: list[Finding] = []
        removed: list[Finding] = []
        changed_severity: list[SeverityChange] = []
        changed_details: list[DetailsChange] = []
        for key in sorted(old.keys() | new.keys()):
            old_remaining, new_remaining = _cancel_exact_matches(
                old.get(key, {}), new.get(key, {})
            )
            for a, b in zip(old_remaining, new_remaining):
                if a.severity != b.severity:
                    changed_severity.append(SeverityChange(a, b))
                else:  # Exact matches are gone, so the message or evidence differs.
                    changed_details.append(DetailsChange(a, b))
            removed.extend(old_remaining[len(new_remaining) :])
            added.extend(new_remaining[len(old_remaining) :])

        return RunDiff(
            added=tuple(added),
            removed=tuple(removed),
            changed_severity=tuple(changed_severity),
            changed_details=tuple(changed_details),
            input_changed=before.input_hash != after.input_hash,
            rulepack_changed=before.rulepack_hash != after.rulepack_hash,
            changed_rule_ids=_changed_rules(before, after),
        )

    def clear(self) -> None:
        """Atomically remove all runs and findings, retaining an empty database."""
        with self._transaction() as con:
            con.execute("DROP TABLE findings; DROP TABLE runs;")
            con.execute(_SCHEMA)
