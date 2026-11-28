"""Check DuckDB history, evidence, and seeded synthetic history errors."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from hashlib import sha256
from pathlib import Path
from random import Random
from unittest.mock import Mock

import pytest

from ledgerlint.evaluation import evaluate
from ledgerlint.generator import generate, write_dataset
from ledgerlint.generator.inject import _inject_errors
from ledgerlint.models import Finding, Line, Voucher
from ledgerlint.rules import history
from ledgerlint.rules.engine import RulePack, load_rule_pack, run_rules


def _voucher(
    key: str,
    posted: str,
    amount: int = 100,
    *,
    party: str | None = "SYN-TEST-PARTY",
    account: str = "6602",
) -> Voucher:
    return Voucher(
        voucher_id=key,
        date=date.fromisoformat(posted),
        period=posted[:7],
        lines=[
            Line(
                account_code=account,
                direction="D",
                amount=amount,
                counterparty=party,
                memo="Synthetic",
            ),
            Line(account_code="1002", direction="C", amount=amount, memo="Synthetic"),
        ],
    )


def _history_pack(**params: dict[str, int]) -> RulePack:
    pack = load_rule_pack()[0].model_dump()
    for rule in pack["rules"]:
        if rule["error_code"] in params:
            rule["enabled"] = True
            rule["params"].update(params[rule["error_code"]])
    return RulePack.model_validate(pack)


def _findings(vouchers: list[Voucher], **params: dict[str, int]) -> list[Finding]:
    return run_rules(vouchers, _history_pack(**params))


def test_repeat_inclusive_window_and_deterministic_ties() -> None:
    """Flag only later vouchers; same-date ties use IDs and same-voucher lines don't count."""
    amount = 2**70 + 1
    a = _voucher("A", "2024-01-01", amount)
    a.lines.extend(a.model_copy(deep=True).lines)
    b = _voucher("B", "2024-02-01", amount)
    c = _voucher("C", "2024-02-01", amount)
    vouchers = [
        c,
        _voucher("D", "2024-03-04", amount),  # 32 days after C
        _voucher("E", "2024-02-01", amount + 1),
        _voucher("F", "2024-02-01", amount, party=None),
        _voucher("G", "2024-02-01", amount, party=None),
        _voucher("H", "2024-02-01", amount, party="SYN-OTHER"),
        _voucher("I", "2024-02-01", amount, account="6601"),
        b,
        a,
    ]
    findings = _findings(vouchers, E06={})
    assert _findings(vouchers[::-1], E06={}) == findings
    assert [(f.voucher_id, f.severity) for f in findings] == [
        ("B", "warn"),
        ("C", "warn"),
    ]
    assert findings[0].evidence == {
        "window_days": 31,
        "matches": [
            {
                "date": "2024-02-01",
                "counterparty": "SYN-TEST-PARTY",
                "account_code": "6602",
                "amount_fen": amount,
                "matched_voucher_id": "A",
                "matched_date": "2024-01-01",
                "days_apart": 31,
            }
        ],
    }
    assert findings[1].evidence["matches"][0]["matched_voucher_id"] == "B"
    assert findings[1].evidence["matches"][0]["days_apart"] == 0
    assert [f.voucher_id for f in _findings(vouchers, E06={"window_days": 0})] == ["C"]
    assert _findings([], E06={}, E07={}) == []


def test_integer_iqr_fences_and_strictly_earlier_history() -> None:
    """Use nearest ranks, exclude all same-date input, and accept exact fence values."""
    base = 2**70 + 1
    history = [
        _voucher(f"H{i}", f"2024-01-0{i + 1}", base + offset)
        for i, offset in enumerate((0, 2, 4, 6))
    ]
    today = [
        _voucher("A", "2024-02-01", base + 12),
        _voucher("B", "2024-02-01", base + 13),
        _voucher("C", "2024-02-01", base - 8),
        _voucher("D", "2024-02-01", base - 9),
        _voucher("E", "2024-02-01", base + 10_000, party="SYN-OTHER"),
        _voucher("F", "2024-02-01", base + 10_000, party=None),
        _voucher("G", "2024-02-01", base + 10_000, account="6601"),
    ]
    future = _voucher("Z", "2024-03-01", base + 1)
    vouchers = [future, *today, *history]
    findings = _findings(vouchers, E07={"min_history": 4})
    assert findings == _findings(vouchers[::-1], E07={"min_history": 4})
    assert [(f.voucher_id, f.severity) for f in findings] == [
        ("B", "warn"),
        ("D", "warn"),
    ]
    assert findings[0].evidence == {
        "k": 2,
        "min_history": 4,
        "lines": [
            {
                "line_index": 0,
                "counterparty": "SYN-TEST-PARTY",
                "account_code": "6602",
                "amount_fen": base + 13,
                "history_size": 4,
                "q1_fen": base,
                "q3_fen": base + 4,
                "iqr_fen": 4,
                "lower_fence_fen": base - 8,
                "upper_fence_fen": base + 12,
            }
        ],
    }
    assert _findings([*history, *today], E07={"min_history": 5}) == []
    assert _findings(vouchers, E07={"min_history": 4, "k": 3}) == []


def test_zero_iqr() -> None:
    """For constant history, the fences collapse to the historical amount."""
    vouchers = [
        _voucher("A", "2024-01-01"),
        _voucher("B", "2024-01-02"),
        _voucher("C", "2024-01-03"),
        _voucher("D", "2024-01-03", 101),
    ]
    (finding,) = _findings(vouchers, E07={"min_history": 2})
    assert finding.voucher_id == "D"
    assert finding.evidence["lines"][0]["iqr_fen"] == 0


def test_history_shares_one_postings_table_in_pack_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One table serves both checks, which still report in configured order."""
    data = generate(600, 11, 0.3, {"E06": 1, "E07": 1})
    repeats = _findings(data.vouchers, E06={})
    outliers = _findings(data.vouchers, E07={})
    assert repeats and outliers
    pack = _history_pack(E06={}, E07={})
    reversed_pack = RulePack(version=pack.version, rules=pack.rules[::-1])

    connect = history.duckdb.connect
    statements: list[str] = []

    @contextmanager
    def track_sql(database: str, *, config: dict[str, str]) -> Iterator[Mock]:
        with connect(database, config=config) as conn:
            proxy = Mock(wraps=conn)
            yield proxy
            statements.extend(call.args[0] for call in proxy.execute.call_args_list)

    monkeypatch.setattr(history.duckdb, "connect", track_sql)
    assert run_rules(data.vouchers, pack) == repeats + outliers
    assert sum("CREATE TABLE postings" in sql for sql in statements) == 1
    statements.clear()
    assert run_rules(data.vouchers, reversed_pack) == outliers + repeats
    assert sum("CREATE TABLE postings" in sql for sql in statements) == 1


def test_history_accepts_the_largest_hugeint_exactly() -> None:
    """The signed 128-bit maximum survives both repeat and quartile queries."""
    maximum = 2**127 - 1
    vouchers = [
        _voucher("A", "2024-01-01", maximum),
        _voucher("B", "2024-01-02", maximum),
        _voucher("C", "2024-01-03", maximum - 1),
    ]
    repeat, outlier = _findings(vouchers, E06={}, E07={"min_history": 1})
    assert (repeat.voucher_id, repeat.error_code) == ("B", "E06")
    assert repeat.evidence["matches"][0]["amount_fen"] == maximum
    assert (outlier.voucher_id, outlier.error_code) == ("C", "E07")
    line = outlier.evidence["lines"][0]
    assert line["q1_fen"] == line["q3_fen"] == maximum
    assert line["amount_fen"] == maximum - 1


@pytest.mark.parametrize("amount", [2**127, 2**128])
def test_history_rejects_amounts_above_hugeint_before_opening_duckdb(
    amount: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An over-limit posting fails only when eligible for enabled history checks."""
    connect = Mock()
    monkeypatch.setattr(history.duckdb, "connect", connect)
    eligible = _voucher("A", "2024-01-01", amount)
    assert _findings([eligible]) == []
    excluded = _voucher("A", "2024-01-01", amount, party=None)
    assert _findings([excluded], E06={}, E07={}) == []
    with pytest.raises(
        ValueError, match=r"History rules support at most .* voucher 'A', line index 0"
    ):
        _findings([eligible], E06={}, E07={})
    connect.assert_not_called()


def test_nearest_rank_quartiles_with_three_prior_postings() -> None:
    """With three postings, ceil(n*q) picks the first and third for Q1 and Q3."""
    vouchers = [
        _voucher("A", "2024-01-01", 1),
        _voucher("B", "2024-01-02", 3),
        _voucher("C", "2024-01-03", 5),
        _voucher("D", "2024-01-04", 14),
    ]
    (finding,) = _findings(vouchers, E07={"min_history": 3})
    assert finding.voucher_id == "D"
    (line,) = finding.evidence["lines"]
    assert (line["history_size"], line["q1_fen"], line["q3_fen"]) == (3, 1, 5)


@pytest.mark.parametrize(
    ("rule", "parameter", "value"),
    [
        ("REPEATED_ENTRY", "window_days", "-1"),
        ("REPEATED_ENTRY", "window_days", "true"),
        ("AMOUNT_OUTLIER", "k", "0"),
        ("AMOUNT_OUTLIER", "k", "1.5"),
        ("AMOUNT_OUTLIER", "min_history", "'4'"),
        ("AMOUNT_OUTLIER", "min_history", "0"),
    ],
)
def test_history_params_are_strict(
    tmp_path: Path, rule: str, parameter: str, value: str
) -> None:
    """YAML overrides reject non-integer and out-of-range history parameters."""
    override = tmp_path / "history.yaml"
    override.write_text(
        f"rules:\n  - id: {rule}\n    enabled: true\n    params:\n"
        f"      {parameter}: {value}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=parameter):
        load_rule_pack(override_path=override)


def test_yaml_opt_in_retains_warn_severity(tmp_path: Path) -> None:
    """Enabling history from YAML preserves its warning severity and untouched params."""
    override = tmp_path / "history.yaml"
    override.write_text(
        "rules:\n"
        "  - {id: REPEATED_ENTRY, enabled: true}\n"
        "  - {id: AMOUNT_OUTLIER, enabled: true, params: {k: 4}}\n",
        encoding="utf-8",
    )
    pack, digest = load_rule_pack(override_path=override)
    assert digest != load_rule_pack()[1]
    assert all(rule.enabled and rule.severity == "warn" for rule in pack.rules[-2:])
    assert pack.rules[-2].params.model_dump() == {"window_days": 31}
    assert pack.rules[-1].params.model_dump() == {"k": 4, "min_history": 8}


def test_repeat_injection_skips_natural_equal_amount_pair() -> None:
    """An existing repeat stays unlabeled; only a changed amount gets an E06 label."""
    baseline = [
        _voucher("A", "2024-01-01", 100),
        _voucher("B", "2024-01-02", 100),
        _voucher("C", "2024-01-03", 200),
    ]
    changed, labels = _inject_errors(
        [voucher.model_copy(deep=True) for voucher in baseline],
        budget=2,
        weights={"E06": 1},
        rng=Random(7),
    )
    assert labels == [("C", "E06")]
    assert changed[:2] == baseline[:2]
    assert changed[2] != baseline[2]
    assert [line.amount for line in changed[2].lines] == [100, 100]


def test_history_injections_preserve_other_rules() -> None:
    """Both labels arise from amount-only changes; E06 sources stay unchanged."""
    n, seed = 600, 11
    mix = {"E06": 1, "E07": 1}
    baseline = generate(n, seed)
    dataset = generate(n, seed, 0.3, mix)
    assert dataset == generate(n, seed, 0.3, dict(reversed(tuple(mix.items()))))
    labels = dict(dataset.labels)
    assert len(labels) == len(dataset.labels)
    assert set(labels.values()) == {"E06", "E07"}
    assert run_rules(dataset.vouchers, _history_pack()) == []
    scales = set()
    for original, changed in zip(baseline.vouchers, dataset.vouchers, strict=True):
        assert (original != changed) == (changed.voucher_id in labels)
        assert original.model_dump(exclude={"lines"}) == changed.model_dump(
            exclude={"lines"}
        )
        for before, after in zip(original.lines, changed.lines, strict=True):
            assert before.model_dump(exclude={"amount"}) == after.model_dump(
                exclude={"amount"}
            )
            if labels.get(changed.voucher_id) == "E07":
                factor, remainder = divmod(after.amount, before.amount)
                assert remainder == 0
                assert factor in {2, 3, 5, 8}
                scales.add(factor)
    assert scales == {2, 3, 5, 8}
    repeats = {f.voucher_id: f for f in _findings(dataset.vouchers, E06={})}
    for voucher_id, code in dataset.labels:
        if code == "E06":
            matches = repeats[voucher_id].evidence["matches"]
            assert any(row["matched_voucher_id"] not in labels for row in matches)
    results = evaluate(
        dataset.vouchers, dataset.labels, _findings(dataset.vouchers, E07={})
    )
    assert results["per_code"]["E07"]["tp"] > 0
    assert results["per_code"]["E07"]["fn"] > 0
    assert generate(2, seed, 1, mix).labels == []


def test_hard_negatives_are_label_free_valid_monthly_payments() -> None:
    """Legitimate rent triggers warnings, never truth labels or stateless errors."""
    dataset = generate(24, 13, months=6, hard_negatives=True)
    assert dataset == generate(24, 13, months=6, hard_negatives=True)
    assert dataset.labels == []
    assert run_rules(dataset.vouchers, _history_pack()) == []
    rent = [v for v in dataset.vouchers if v.lines[0].memo == "Synthetic monthly rent"]
    assert [v.date for v in rent] == [date(2024, month, 1) for month in range(1, 7)]
    findings = _findings(dataset.vouchers, E06={})
    assert [f.voucher_id for f in findings] == [v.voucher_id for v in rent[1:]]
    stats = evaluate(dataset.vouchers, dataset.labels, findings)["per_code"]["E06"]
    assert stats["fp"] == 5
    assert stats["false_positive_rate"] == 5 / 24


@pytest.mark.parametrize(
    ("n", "seed", "rate", "months", "vouchers_hash", "labels_hash"),
    [
        (
            1000,
            112,
            0,
            15,
            "199b48ae612bed81993580970dd6bf8867c17f91acc0eb1049fd879bca04faf3",
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        ),
        (
            2000,
            487,
            0.1,
            4,
            "53fd58d2df3c8f678542e69443a1a3c8b36f280d01a259100365b360a86df82d",
            "50dfa6c4d32f3bdf8a9fd20b596a0e93ec73da9a324f62fc4f866810d1188376",
        ),
        (
            1,
            1,
            1,
            1,
            "135bdcfe352600d48420c9e86017a78ad6483983a520c3b8027dcab5d6fed764",
            "78600be7f4f568331b6e9bbc78d0d79e56c0a3c5add30d89b9a9475f3241aaea",
        ),
    ],
)
def test_default_generator_bytes_match_pinned_digests(
    tmp_path: Path,
    n: int,
    seed: int,
    rate: float,
    months: int,
    vouchers_hash: str,
    labels_hash: str,
) -> None:
    """Compare both default generator JSONL outputs against pinned digests."""
    write_dataset(generate(n, seed, rate, months=months), tmp_path)
    assert (
        sha256((tmp_path / "vouchers.jsonl").read_bytes()).hexdigest() == vouchers_hash
    )
    assert sha256((tmp_path / "labels.jsonl").read_bytes()).hexdigest() == labels_hash
