"""Verify persistence, fingerprints, and multiset diffs over synthetic runs."""

import datetime as dt
import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from ledgerlint import __version__
from ledgerlint.models import Direction, Finding, Line, Severity, Voucher
from ledgerlint.rules.engine import RulePack, load_rule_pack, run_rules
from ledgerlint.store import (
    DetailsChange,
    RunDiff,
    SeverityChange,
    SnapshotStore,
    hash_vouchers,
)


@pytest.fixture
def store(tmp_path: Path) -> SnapshotStore:
    """Use a separate on-disk database per test."""
    return SnapshotStore(tmp_path / "snapshots.duckdb")


def _voucher(voucher_id: str = "V1", **fields: object) -> Voucher:
    return Voucher.model_validate(
        {
            "voucher_id": voucher_id,
            "date": dt.date(2024, 2, 1),
            "period": "2024-02",
            "lines": [_line("1001", "D", 1), _line("1002", "C", 1)],
            **fields,
        }
    )


def _line(code: str, direction: Direction, amount: int) -> Line:
    return Line(account_code=code, direction=direction, amount=amount, memo="Synthetic")


def _tax_voucher(tax_amount: int) -> Voucher:
    return _voucher(
        tax_rate_bp=100,
        tax_amount=tax_amount,
        lines=[
            _line("6001", "C", 100),
            _line("222102", "C", tax_amount),
            _line("1002", "D", 100 + tax_amount),
        ],
    )


def _finding(line_index: int, severity: Severity = "error") -> Finding:
    return Finding(
        voucher_id="V1",
        rule_id="ACCOUNT_DIRECTION",
        error_code="E05",
        severity=severity,
        message="Synthetic line direction",
        evidence={
            "line_index": line_index,
            "nested": [{"b": [2**53 + 1, None, False], "a": "\u5408\u6210"}],
        },
    )


def test_canonical_input_hash() -> None:
    """Pin compact UTF-8 JSON, strict dates, nulls, exact integers, and array order."""
    line = _line("1002", "D", 2**53 + 1).model_copy(update={"memo": "\u5408\u6210"})
    voucher = _voucher(lines=[line])
    canonical = (
        '[{"date":"2024-02-01","invoice_no":null,"lines":[{"account_code":"1002",'
        r'"amount":9007199254740993,"counterparty":null,"direction":"D","memo":"\u5408\u6210"}],'
        '"period":"2024-02","tax_amount":null,"tax_rate_bp":null,"voucher_id":"V1"}]'
    )
    digest = hash_vouchers(iter([voucher]))
    assert digest == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert digest == hash_vouchers(
        [Voucher.model_validate_json(voucher.model_dump_json())]
    )
    assert hash_vouchers([]) == hashlib.sha256(b"[]").hexdigest()

    other = _voucher("V2")
    assert hash_vouchers([voucher, other]) != hash_vouchers([other, voucher])
    credit = _line("1002", "C", 2**53 + 1)
    assert hash_vouchers([_voucher(lines=[line, credit])]) != hash_vouchers(
        [_voucher(lines=[credit, line])]
    )


def test_run_persistence_and_identical_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reopen the file, check metadata, and verify evidence isolation and equal reruns."""
    marker = "SYNTHETIC_DO_NOT_CAPTURE"
    monkeypatch.setenv("LEDGERLINT_TEST_CREDENTIAL", marker)
    pack, pack_hash = load_rule_pack()
    vouchers = [_voucher("V2", invoice_no="SYN-1"), _voucher("V1", invoice_no="SYN-1")]
    findings = run_rules(vouchers, pack)
    assert len(findings) == 2 and all(f.error_code == "E03" for f in findings)
    expected = [f.model_copy(deep=True) for f in findings]
    path = tmp_path / "persistent.duckdb"
    store = SnapshotStore(str(path))
    first = store.append_run(iter(vouchers), pack, iter(findings))
    second = store.append_run(vouchers, pack, run_rules(vouchers, pack))
    assert first.run_id != second.run_id
    assert first.created_at.tzinfo is dt.UTC
    assert first.input_hash == second.input_hash == hash_vouchers(vouchers)
    assert first.rulepack_hash == second.rulepack_hash == pack_hash
    assert first.rulepack_version == pack.version and first.tool_version == __version__
    assert json.loads(first.params_json) == pack.model_dump(mode="json")
    assert (
        findings == expected
    )  # Saving did not change the original shared E03 evidence.

    reopened = SnapshotStore(path)
    assert reopened.get_run(first.run_id) == first
    assert reopened.get_run(second.run_id) == second
    returned = reopened.get_findings(first.run_id)
    assert returned == expected  # Full records, including evidence and append order.
    returned[0].evidence["voucher_ids"].clear()
    assert returned[1] == expected[1]
    findings[0].evidence["voucher_ids"].append("V3")
    assert reopened.get_findings(first.run_id) == expected
    assert reopened.diff(first.run_id, second.run_id) == RunDiff(
        (), (), (), (), False, False, ()
    )
    assert marker.encode("utf-8") not in path.read_bytes()
    with duckdb.connect(str(path), read_only=True) as con:
        assert con.execute("SHOW TABLES").fetchall() == [("findings",), ("runs",)]
        runs = con.execute("SELECT * FROM runs").fetchall()
        findings_rows = con.execute("SELECT * FROM findings").fetchall()
    assert all(
        marker not in str(value) for row in runs + findings_rows for value in row
    )


def test_one_rule_parameter_changes_diff(store: SnapshotStore, tmp_path: Path) -> None:
    """Changing only the tax tolerance adds an E02 finding linked to that rule."""
    base, base_hash = load_rule_pack()
    override = tmp_path / "tolerance.yaml"
    override.write_text(
        "rules: [{id: TAX_MISCALC, params: {tolerance_fen: 0}}]", encoding="utf-8"
    )
    strict, strict_hash = load_rule_pack(override_path=override)
    vouchers = [_tax_voucher(2)]
    original = run_rules(vouchers, base)
    adjusted = run_rules(vouchers, strict)
    assert original == []
    (tax_finding,) = adjusted
    assert (tax_finding.rule_id, tax_finding.error_code) == ("TAX_MISCALC", "E02")
    assert tax_finding.evidence["tolerance_fen"] == 0
    first = store.append_run(vouchers, base, original)
    second = store.append_run(vouchers, strict, adjusted)
    assert first.rulepack_hash == base_hash != strict_hash == second.rulepack_hash
    assert store.diff(first.run_id, second.run_id) == RunDiff(
        (tax_finding,), (), (), (), False, True, ("TAX_MISCALC",)
    )
    assert store.diff(second.run_id, first.run_id) == RunDiff(
        (), (tax_finding,), (), (), False, True, ("TAX_MISCALC",)
    )

    # Effective config changes are visible even if no findings change.
    quiet = store.append_run([], strict, [])
    base_quiet = store.append_run([], base, [])
    assert store.diff(base_quiet.run_id, quiet.run_id) == RunDiff(
        (), (), (), (), False, True, ("TAX_MISCALC",)
    )


@pytest.mark.parametrize("severity", ["error", "warn"])
def test_retained_tax_finding(
    store: SnapshotStore, tmp_path: Path, severity: Severity
) -> None:
    """Changing E02 evidence preserves identity, with severity changes taking precedence."""
    base, _ = load_rule_pack()
    override = tmp_path / "tax.yaml"
    severity_edit = ", severity: warn" if severity == "warn" else ""
    override.write_text(
        "rules: [{id: TAX_MISCALC, params: {tolerance_fen: 2}" + severity_edit + "}]",
        encoding="utf-8",
    )
    effective, _ = load_rule_pack(override_path=override)
    vouchers = [_tax_voucher(4)]  # Expected tax is 1 fen; both tolerances flag 4 fen.
    (old,) = run_rules(vouchers, base)
    (new,) = run_rules(vouchers, effective)
    assert old.rule_id == new.rule_id == "TAX_MISCALC"
    assert (old.evidence["tolerance_fen"], new.evidence["tolerance_fen"]) == (1, 2)
    assert (old.severity, new.severity) == ("error", severity)
    first = store.append_run(vouchers, base, [old])
    second = store.append_run(vouchers, effective, [new])
    assert store.diff(first.run_id, second.run_id) == RunDiff(
        added=(),
        removed=(),
        changed_severity=(SeverityChange(old, new),) if severity == "warn" else (),
        changed_details=(DetailsChange(old, new),) if severity == "error" else (),
        input_changed=False,
        rulepack_changed=True,
        changed_rule_ids=("TAX_MISCALC",),
    )


def test_duplicate_invoice_group_grows(store: SnapshotStore) -> None:
    """Only the new voucher is added when an existing duplicate group grows."""
    pack, _ = load_rule_pack()
    v1, v2, v3 = (_voucher(f"V{i}", invoice_no="SYN-1") for i in (1, 2, 3))
    old_vouchers = [v2, v1]
    new_vouchers = [v3, v2, v1]
    old_v2, old_v1 = run_rules(old_vouchers, pack)
    new_v3, new_v2, new_v1 = run_rules(new_vouchers, pack)
    assert (old_v1.evidence["voucher_count"], new_v1.evidence["voucher_count"]) == (
        2,
        3,
    )
    first = store.append_run(old_vouchers, pack, [old_v2, old_v1])
    second = store.append_run(new_vouchers, pack, [new_v3, new_v2, new_v1])
    assert store.diff(first.run_id, second.run_id) == RunDiff(
        (new_v3,),
        (),
        (),
        (DetailsChange(old_v1, new_v1), DetailsChange(old_v2, new_v2)),
        True,
        False,
        (),
    )


def test_actual_rule_severity_override(store: SnapshotStore, tmp_path: Path) -> None:
    """A pack severity override changes the existing finding, not its identity."""
    base, _ = load_rule_pack()
    override = tmp_path / "severity.yaml"
    override.write_text(
        "rules: [{id: UNBALANCED_ENTRY, severity: warn}]", encoding="utf-8"
    )
    effective, _ = load_rule_pack(override_path=override)
    vouchers = [_voucher(lines=[_line("1002", "D", 50)])]
    (error,) = run_rules(vouchers, base)
    (warning,) = run_rules(vouchers, effective)
    assert (error.severity, warning.severity) == ("error", "warn")
    first = store.append_run(vouchers, base, [error])
    second = store.append_run(vouchers, effective, [warning])
    assert store.diff(first.run_id, second.run_id) == RunDiff(
        (),
        (),
        (SeverityChange(error, warning),),
        (),
        False,
        True,
        ("UNBALANCED_ENTRY",),
    )


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        pytest.param(
            [_finding(0), _finding(1)],
            [_finding(1)],
            RunDiff((), (_finding(0),), (), (), False, False, ()),
            id="remove-first",
        ),
        pytest.param(
            [_finding(0), _finding(1, "warn")],
            [_finding(1, "warn")],
            RunDiff((), (_finding(0),), (), (), False, False, ()),
            id="retain-warning",
        ),
        pytest.param(
            [_finding(1)],
            [_finding(0), _finding(1)],
            RunDiff((_finding(0),), (), (), (), False, False, ()),
            id="add-first",
        ),
        pytest.param(
            [_finding(0), _finding(1), _finding(2)],
            [_finding(0), _finding(2)],
            RunDiff((), (_finding(1),), (), (), False, False, ()),
            id="remove-middle",
        ),
        pytest.param(
            [_finding(0), _finding(1)],
            [_finding(1), _finding(2)],
            RunDiff(
                (), (), (), (DetailsChange(_finding(0), _finding(2)),), False, False, ()
            ),
            id="pair-only-leftovers",
        ),
    ],
)
def test_duplicate_findings_cancel_exact_matches(
    store: SnapshotStore, before: list[Finding], after: list[Finding], expected: RunDiff
) -> None:
    """Pin additions, deletions, and changed pairs without disturbing retained findings."""
    pack, _ = load_rule_pack()
    first = store.append_run([], pack, before)
    second = store.append_run([], pack, after)
    reordered_before = store.append_run([], pack, reversed(before))
    reordered_after = store.append_run([], pack, reversed(after))
    assert store.diff(first.run_id, second.run_id) == expected
    assert store.diff(reordered_before.run_id, reordered_after.run_id) == expected


def test_duplicate_voucher_id_retains_unchanged_e01(store: SnapshotStore) -> None:
    """Deleting one voucher removes only its E01 hit when both share an ID."""
    pack, _ = load_rule_pack()
    removed = _voucher("DUP", lines=[_line("1002", "D", 100), _line("1001", "C", 50)])
    retained = _voucher("DUP", lines=[_line("1002", "D", 100), _line("1001", "C", 90)])
    removed_hit, retained_hit = run_rules([removed, retained], pack)
    assert removed_hit.error_code == retained_hit.error_code == "E01"
    assert removed_hit.evidence["difference_fen"] == 50
    assert retained_hit.evidence["difference_fen"] == 10
    remaining = store.append_run([retained], pack, run_rules([retained], pack))
    expected = RunDiff((), (removed_hit,), (), (), True, False, ())
    for vouchers in ([removed, retained], [retained, removed]):
        first = store.append_run(vouchers, pack, run_rules(vouchers, pack))
        assert store.diff(first.run_id, remaining.run_id) == expected


def test_duplicate_multiset_pairing(store: SnapshotStore) -> None:
    """Cancel one copy per exact pair, then sort and pair the remaining copies."""
    pack, _ = load_rule_pack()
    line_0 = _finding(0).model_copy(update={"message": "A"})
    line_0_warn = line_0.model_copy(update={"severity": "warn"})
    line_0_old = line_0.model_copy(update={"message": "Z"})
    line_0_new = line_0.model_copy(update={"message": "B"})
    retained = line_0.model_copy(update={"message": "C"})
    line_1 = _finding(1).model_copy(update={"message": "0"})
    line_2 = _finding(2)
    line_3_warn = _finding(3, "warn").model_copy(update={"message": "0"})
    other_voucher = line_0.model_copy(update={"voucher_id": "V2"})
    before = [line_0_warn, line_1, retained, line_0_old, line_2, line_0, line_0]
    after = [
        other_voucher,
        line_0_warn,
        line_3_warn,
        line_0_new,
        line_0,
        retained,
        line_0_warn,
    ]
    first = store.append_run([], pack, before)
    second = store.append_run([], pack, after)
    reordered_before = store.append_run([], pack, reversed(before))
    reordered_after = store.append_run([], pack, reversed(after))
    assert store.get_findings(first.run_id) == before
    assert store.get_findings(second.run_id) == after
    expected = RunDiff(
        (other_voucher,),
        (line_2,),
        (SeverityChange(line_0, line_0_warn), SeverityChange(line_1, line_3_warn)),
        (DetailsChange(line_0_old, line_0_new),),
        False,
        False,
        (),
    )
    assert store.diff(first.run_id, second.run_id) == expected
    assert store.diff(reordered_before.run_id, reordered_after.run_id) == expected
    assert store.diff(second.run_id, reordered_after.run_id) == RunDiff(
        (), (), (), (), False, False, ()
    )


@pytest.mark.parametrize(
    "change",
    [
        {"voucher_id": "V2"},
        {"rule_id": "SYNTHETIC_OTHER_RULE"},
        {"error_code": "SYNTHETIC_OTHER_CODE"},
    ],
)
def test_finding_identity_fields(
    store: SnapshotStore, change: dict[str, object]
) -> None:
    """Voucher ID, rule ID, and error code each participate in finding identity."""
    pack, _ = load_rule_pack()
    finding = _finding(0)
    replacement = finding.model_copy(update={**change, "severity": "warn"})
    first = store.append_run([], pack, [finding])
    second = store.append_run([], pack, [replacement])
    assert store.diff(first.run_id, second.run_id) == RunDiff(
        (replacement,), (finding,), (), (), False, False, ()
    )


@pytest.mark.parametrize(
    "change",
    [{"message": "Different synthetic message"}, {"evidence": {"line_index": 1}}],
)
def test_finding_detail_fields(store: SnapshotStore, change: dict[str, object]) -> None:
    """Message and evidence changes retain identity and appear as details changes."""
    pack, _ = load_rule_pack()
    finding = _finding(0)
    replacement = finding.model_copy(update=change)
    first = store.append_run([], pack, [finding])
    second = store.append_run([], pack, [replacement])
    assert store.diff(first.run_id, second.run_id) == RunDiff(
        (), (), (), (DetailsChange(finding, replacement),), False, False, ()
    )


def test_canonical_evidence_keys(store: SnapshotStore) -> None:
    """Changing evidence object key order, even nested, is not a details change."""
    pack, _ = load_rule_pack()
    finding = _finding(0)
    other = finding.model_copy(
        update={
            "evidence": {
                "nested": [{"a": "\u5408\u6210", "b": [2**53 + 1, None, False]}],
                "line_index": 0,
            }
        }
    )
    assert list(finding.evidence) != list(other.evidence)
    first = store.append_run([], pack, [finding])
    second = store.append_run([], pack, [other])
    assert store.diff(first.run_id, second.run_id) == RunDiff(
        (), (), (), (), False, False, ()
    )


def test_independent_metadata_differences(store: SnapshotStore) -> None:
    """Input-only, pack version/order-only, and removed-rule edits are distinct."""
    pack, _ = load_rule_pack()
    first = store.append_run([], pack, [])
    input_only = store.append_run([_voucher()], pack, [])
    assert store.diff(first.run_id, input_only.run_id) == RunDiff(
        (), (), (), (), True, False, ()
    )

    for updated in (
        RulePack(version=pack.version + 1, rules=pack.rules),
        RulePack(version=pack.version, rules=tuple(reversed(pack.rules))),
    ):
        other = store.append_run([], updated, [])
        assert store.diff(first.run_id, other.run_id) == RunDiff(
            (), (), (), (), False, True, ()
        )

    reduced = RulePack(version=pack.version, rules=pack.rules[:1])
    reduced_run = store.append_run([], reduced, [])
    missing_rules = tuple(sorted(rule.id for rule in pack.rules[1:]))
    assert store.diff(first.run_id, reduced_run.run_id) == RunDiff(
        (), (), (), (), False, True, missing_rules
    )
    assert store.diff(reduced_run.run_id, first.run_id) == RunDiff(
        (), (), (), (), False, True, missing_rules
    )


def test_failed_append_is_atomic(tmp_path: Path) -> None:
    """A SQL failure after one valid finding rolls back the run and its findings."""
    path = tmp_path / "rollback.duckdb"
    store = SnapshotStore(path)
    pack, _ = load_rule_pack()
    finding = _finding(0)
    previous = store.append_run([], pack, [finding])
    invalid = finding.model_copy(update={"severity": "invalid"})
    with pytest.raises(duckdb.ConstraintException):
        store.append_run([], pack, [finding, invalid])
    with duckdb.connect(str(path), read_only=True) as con:
        assert con.execute("SELECT run_id FROM runs").fetchall() == [(previous.run_id,)]
        assert con.execute("SELECT run_id FROM findings").fetchall() == [
            (previous.run_id,)
        ]
    assert store.get_findings(previous.run_id) == [finding]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        pytest.param((1, 2), "must round-trip", id="tuple"),
        pytest.param(float("inf"), "Out of range float values", id="positive-inf"),
        pytest.param(float("-inf"), "Out of range float values", id="negative-inf"),
        pytest.param(float("nan"), "Out of range float values", id="nan"),
    ],
)
def test_lossy_evidence_is_rejected(
    store: SnapshotStore, value: object, message: str
) -> None:
    """Do not coerce tuples to lists or serialize non-finite numbers as JSON."""
    pack, _ = load_rule_pack()
    finding = _finding(0).model_copy(update={"evidence": {"value": value}})
    with pytest.raises(ValueError, match=message):
        store.append_run([], pack, [finding])
    assert finding.evidence["value"] is value


def test_unknown_run_id_names_missing_id(store: SnapshotStore) -> None:
    """Both getters and either diff argument identify the unknown run."""
    pack, _ = load_rule_pack()
    saved = store.append_run([], pack, [])
    message = "unknown run_id: 'nope'"
    with pytest.raises(KeyError, match=message):
        store.get_run("nope")
    with pytest.raises(KeyError, match=message):
        store.get_findings("nope")
    with pytest.raises(KeyError, match=message):
        store.diff("nope", saved.run_id)
    with pytest.raises(KeyError, match=message):
        store.diff(saved.run_id, "nope")


def test_clear_removes_every_run_and_all_findings(store: SnapshotStore) -> None:
    """Clear is store-wide, repeatable, and leaves the store available for new runs."""
    pack, _ = load_rule_pack()
    first = store.append_run([], pack, [_finding(0)])
    second = store.append_run([], pack, [_finding(1)])
    store.clear()
    store.clear()
    for run in (first, second):
        with pytest.raises(KeyError):
            store.get_run(run.run_id)
        with pytest.raises(KeyError):
            store.get_findings(run.run_id)
    saved = store.append_run([], pack, [])
    assert store.get_findings(saved.run_id) == []
    assert store.diff(saved.run_id, saved.run_id) == RunDiff(
        (), (), (), (), False, False, ()
    )
