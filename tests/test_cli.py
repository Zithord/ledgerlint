"""Exercise the local CLI through Typer with synthetic data and a real store."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ledgerlint import __version__
from ledgerlint.cli import app
from ledgerlint.generator import Dataset, read_dataset, write_dataset
from ledgerlint.models import Line, Voucher
from ledgerlint.rules.engine import load_rule_pack
from ledgerlint.store import hash_vouchers

_RUNNER = CliRunner()
_FINDING_FIELDS = {
    "voucher_id",
    "rule_id",
    "error_code",
    "severity",
    "message",
    "evidence",
}


def _ok(*args: str) -> str:
    result = _RUNNER.invoke(app, args)
    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stderr == ""
    return result.stdout


def _json(output: str) -> dict[str, Any]:
    assert len(output.splitlines()) == 1
    value = json.loads(output)
    assert isinstance(value, dict)
    return value


def _error(*args: str, contains: str) -> None:
    result = _RUNNER.invoke(app, args)
    assert result.exit_code == 1, (result.output, result.exception)
    assert result.stdout == ""
    assert len(result.stderr.splitlines()) == 1
    assert result.stderr.startswith("Error: ")
    assert contains in result.stderr
    assert "Traceback" not in result.stderr


def _generate(directory: Path, rate: str = "0") -> str:
    return _ok(
        "gen", "--n", "12", "--seed", "1", "--error-rate", rate, "--out", str(directory)
    )


def _files(directory: Path) -> tuple[bytes, bytes]:
    return (directory / "vouchers.jsonl").read_bytes(), (
        directory / "labels.jsonl"
    ).read_bytes()


def test_end_to_end_default_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Generate, run, score, and diff without passing the shared default store."""
    monkeypatch.chdir(tmp_path)
    data = Path("data")
    assert "Wrote 12 vouchers" in _generate(data, "1")
    source_files = _files(data)
    run = _json(_ok("run", "--data", str(data), "--json"))
    assert Path("runs.duckdb").is_file()
    assert set(run) == {
        "run_id",
        "created_at",
        "input_hash",
        "rulepack_hash",
        "rulepack_version",
        "tool_version",
        "findings",
    }
    assert datetime.fromisoformat(run["created_at"]).tzinfo == UTC
    assert run["input_hash"] == hash_vouchers(read_dataset(data).vouchers)
    pack, pack_hash = load_rule_pack()
    assert run["rulepack_hash"] == pack_hash
    assert run["rulepack_version"] == pack.version
    assert run["tool_version"] == __version__
    assert run["findings"]
    for finding in run["findings"]:
        assert set(finding) == _FINDING_FIELDS
        assert finding["severity"] in {"error", "warn"}
        assert isinstance(finding["evidence"], dict)

    eval_args = ("eval", "--data", str(data), "--run", run["run_id"])
    scored = _ok(*eval_args, "--json")
    assert scored == _ok(*eval_args, "--json")
    evaluation = _json(scored)
    assert list(evaluation) == ["run_id", "clean_vouchers", "per_code", "overall"]
    assert evaluation["run_id"] == run["run_id"]
    codes = list(evaluation["per_code"])
    assert len(codes) > 1
    assert codes == sorted(codes)
    assert evaluation["overall"]["tp"] > 0
    markdown = _ok(*eval_args)
    assert "| Error code | TP | FP | FN | Precision | Recall |" in markdown
    assert "| **Overall** |" in markdown

    second = _json(_ok("run", "--data", str(data), "--json"))
    assert run["run_id"] != second["run_id"]
    assert run["findings"] == second["findings"]
    assert _json(_ok("diff", run["run_id"], second["run_id"], "--json")) == {
        "run_a": run["run_id"],
        "run_b": second["run_id"],
        "input_changed": False,
        "rulepack_changed": False,
        "changed_rule_ids": [],
        "added": [],
        "removed": [],
        "changed_severity": [],
        "changed_details": [],
    }
    assert _files(data) == source_files


def test_gen_is_byte_reproducible(tmp_path: Path) -> None:
    """Identical CLI options generate identical voucher and label files."""
    first, second = tmp_path / "first", tmp_path / "second"
    _generate(first, "0.8")
    _generate(second, "0.8")
    assert _files(first) == _files(second)


def _voucher(number: int, after: bool) -> Voucher:
    return Voucher(
        voucher_id=f"SYN-V-{number:03d}",
        date=date(2024, 1, 2 if after else 1),
        period="2024-02",
        tax_rate_bp=1300,
        tax_amount=1400,
        lines=[
            Line(
                account_code="1122",
                direction="D",
                amount=13000 if after else 12000,
                memo="",
            ),
            Line(account_code="6001", direction="C", amount=10000, memo=""),
            Line(account_code="222102", direction="C", amount=1300, memo=""),
        ],
    )


def _keys(vouchers: range, *rules: tuple[str, str]) -> list[tuple[str, str, str]]:
    return [(f"SYN-V-{i:03d}", rule, code) for i in vouchers for rule, code in rules]


def _key(finding: dict[str, Any]) -> tuple[str, str, str]:
    assert set(finding) == _FINDING_FIELDS
    return finding["voucher_id"], finding["rule_id"], finding["error_code"]


def test_many_changes_have_exact_diff_order(tmp_path: Path) -> None:
    """Diff sections preserve key order and render complete representative text rows."""
    before_data, after_data = tmp_path / "before", tmp_path / "after"
    write_dataset(
        Dataset([_voucher(i, False) for i in reversed(range(24))], []), before_data
    )
    write_dataset(
        Dataset([_voucher(i, True) for i in reversed(range(8, 32))], []), after_data
    )
    override = tmp_path / "warn.yaml"
    override.write_text(
        "rules:\n  - {id: TAX_MISCALC, severity: warn}\n", encoding="utf-8"
    )
    store = ("--store", str(tmp_path / "custom.duckdb"))
    before = _json(_ok("run", "--data", str(before_data), *store, "--json"))
    after = _json(
        _ok(
            "run",
            "--data",
            str(after_data),
            "--override",
            str(override),
            *store,
            "--json",
        )
    )
    args = ("diff", before["run_id"], after["run_id"], *store)
    report = _ok(*args, "--json")
    assert report == _ok(*args, "--json")
    changes = _json(report)
    assert list(changes) == [
        "run_a",
        "run_b",
        "input_changed",
        "rulepack_changed",
        "changed_rule_ids",
        "added",
        "removed",
        "changed_severity",
        "changed_details",
    ]
    assert changes["run_a"] == before["run_id"]
    assert changes["run_b"] == after["run_id"]
    assert changes["input_changed"] is True
    assert changes["rulepack_changed"] is True
    assert changes["changed_rule_ids"] == ["TAX_MISCALC"]

    date = ("DATE_OUT_OF_PERIOD", "E04")
    tax = ("TAX_MISCALC", "E02")
    balance = ("UNBALANCED_ENTRY", "E01")
    expected = {
        "added": _keys(range(24, 32), date, tax, balance),
        "removed": _keys(range(8), date, tax, balance),
        "changed_severity": _keys(range(8, 24), tax),
        "changed_details": _keys(range(8, 24), date, balance),
    }
    for section in ("added", "removed"):
        assert [_key(finding) for finding in changes[section]] == expected[section]
    for section in ("changed_severity", "changed_details"):
        for side in ("before", "after"):
            assert [_key(pair[side]) for pair in changes[section]] == expected[section]
        assert all(set(pair) == {"before", "after"} for pair in changes[section])
    assert all(
        pair["before"]["severity"] == "error" and pair["after"]["severity"] == "warn"
        for pair in changes["changed_severity"]
    )
    assert all(
        pair["before"]["evidence"] != pair["after"]["evidence"]
        for pair in changes["changed_details"]
    )

    human = _ok(*args).splitlines()
    assert human[:4] == [
        f"Run diff: {before['run_id']} -> {after['run_id']}",
        "Input changed: yes",
        "Rule pack changed: yes",
        "Changed rule IDs: TAX_MISCALC",
    ]
    first_rows = {
        "added": (
            "  SYN-V-024 DATE_OUT_OF_PERIOD E04 [error] "
            "Voucher date is outside its declared period."
        ),
        "removed": (
            "  SYN-V-000 DATE_OUT_OF_PERIOD E04 [error] "
            "Voucher date is outside its declared period."
        ),
        "changed_severity": "  SYN-V-008 TAX_MISCALC E02 [error -> warn]",
        "changed_details": (
            "  SYN-V-008 DATE_OUT_OF_PERIOD E04 [error] "
            "Voucher date is outside its declared period. "
            '{"date": "2024-01-01", "date_period": "2024-01", "period": "2024-02"} -> '
            "Voucher date is outside its declared period. "
            '{"date": "2024-01-02", "date_period": "2024-01", "period": "2024-02"}'
        ),
    }
    cursor = 4
    for section, keys in expected.items():
        assert (
            human[cursor] == f"{section.replace('_', ' ').capitalize()} ({len(keys)}):"
        )
        rows = human[cursor + 1 : cursor + 1 + len(keys)]
        assert [tuple(row.split()[:3]) for row in rows] == keys
        assert rows[0] == first_rows[section]
        cursor += len(keys) + 1
    assert cursor == len(human)


def test_eval_scores_stored_findings_with_custom_store(tmp_path: Path) -> None:
    """A disabled rule stays disabled in eval; undefined ratios serialize as null."""
    data = tmp_path / "data"
    voucher = _voucher(1, False)
    write_dataset(Dataset([voucher], [(voucher.voucher_id, "E02")]), data)
    overrides = tmp_path / "disabled.yaml"
    overrides.write_text(
        "rules:\n  - {id: TAX_MISCALC, enabled: false}\n", encoding="utf-8"
    )
    store = ("--store", str(tmp_path / "custom.duckdb"))
    run = _json(
        _ok("run", "--data", str(data), "--override", str(overrides), *store, "--json")
    )
    report = _json(
        _ok("eval", "--data", str(data), "--run", run["run_id"], *store, "--json")
    )
    assert [finding["error_code"] for finding in run["findings"]] == ["E01", "E04"]
    assert report["clean_vouchers"] == 0
    assert report["per_code"]["E02"] == {
        "tp": 0,
        "fp": 0,
        "fn": 1,
        "precision": None,
        "recall": 0.0,
        "f1": 0.0,
        "false_positive_rate": None,
    }
    assert report["overall"] == {
        "tp": 0,
        "fp": 2,
        "fn": 1,
        "precision": 0.0,
        "recall": 0.0,
        "f1": 0.0,
        "false_positive_rate": None,
    }


def test_eval_refuses_mismatched_vouchers(tmp_path: Path) -> None:
    """Eval refuses to compare differently hashed vouchers, including in JSON mode."""
    data = tmp_path / "data"
    _generate(data)
    store = ("--store", str(tmp_path / "custom.duckdb"))
    run = _json(_ok("run", "--data", str(data), *store, "--json"))
    different = tmp_path / "different"
    dataset = read_dataset(data)
    write_dataset(Dataset(list(reversed(dataset.vouchers)), dataset.labels), different)
    _error(
        "eval",
        "--data",
        str(different),
        "--run",
        run["run_id"],
        *store,
        "--json",
        contains="Input hash mismatch",
    )


@pytest.mark.parametrize(
    ("content", "diagnostic"),
    [
        ("rules: [\n", "Invalid rule pack YAML"),
        ("rules:\n  - {id: SYN-UNKNOWN}\n", "unknown rule id in overrides"),
        (
            "rules:\n  - {id: UNBALANCED_ENTRY, enabled: false}\n",
            "E01 (UNBALANCED_ENTRY) cannot be disabled",
        ),
    ],
)
def test_run_rejects_invalid_override(
    tmp_path: Path, content: str, diagnostic: str
) -> None:
    """YAML syntax and rule validation failures give a one-line error and no run."""
    data = tmp_path / "data"
    _generate(data)
    override = tmp_path / "invalid.yaml"
    override.write_text(content, encoding="utf-8")
    store = tmp_path / "custom.duckdb"
    _error(
        "run",
        "--data",
        str(data),
        "--override",
        str(override),
        "--store",
        str(store),
        "--json",
        contains=diagnostic,
    )
    assert not store.exists()


def test_missing_dataset_and_invalid_generation(tmp_path: Path) -> None:
    """Missing files and invalid rates are reported without a traceback."""
    missing = str(tmp_path / "missing")
    _error("run", "--data", missing, contains="vouchers.jsonl")
    _error("eval", "--data", missing, "--run", "missing", contains="vouchers.jsonl")
    _error(
        "gen",
        "--n",
        "1",
        "--seed",
        "1",
        "--out",
        missing,
        "--error-rate",
        "nan",
        contains="error_rate must be between 0 and 1",
    )


def test_clear_requires_yes_and_keeps_data(tmp_path: Path) -> None:
    """Clear does not prompt, only deletes snapshots, and leaves an empty usable store."""
    data = tmp_path / "data"
    _generate(data, "1")
    original = _files(data)
    store_path = tmp_path / "custom.duckdb"
    store = ("--store", str(store_path))
    _error("clear", *store, contains="without --yes")
    assert not store_path.exists()
    run = _json(_ok("run", "--data", str(data), *store, "--json"))
    _error("clear", *store, contains="without --yes")
    _ok("eval", "--data", str(data), "--run", run["run_id"], *store)
    assert "Cleared snapshots" in _ok("clear", *store, "--yes")
    assert store_path.is_file()
    diagnostic = f"unknown run_id: {run['run_id']!r}"
    _error(
        "eval", "--data", str(data), "--run", run["run_id"], *store, contains=diagnostic
    )
    _error("diff", run["run_id"], run["run_id"], *store, "--json", contains=diagnostic)
    replacement = _ok("run", "--data", str(data), *store)
    assert replacement.startswith("Run ID: ")
    assert f"Findings: {len(run['findings'])} (" in replacement
    assert _files(data) == original
