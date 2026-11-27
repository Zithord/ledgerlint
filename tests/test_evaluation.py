"""Pin pair matching, clean-voucher flag rates, and default-rule performance."""

import json
from datetime import date

import pytest

from ledgerlint.evaluation import evaluate, render_markdown
from ledgerlint.generator import generate
from ledgerlint.models import Finding, Voucher
from ledgerlint.rules.engine import load_rule_pack, run_rules


def _voucher(voucher_id: str) -> Voucher:
    return Voucher(
        voucher_id=voucher_id, date=date(2024, 1, 1), period="2024-01", lines=[]
    )


def _finding(voucher_id: str, code: str) -> Finding:
    return Finding(
        voucher_id=voucher_id,
        rule_id=f"SYN-{code}",
        error_code=code,
        severity="error",
        message="Synthetic finding",
        evidence={},
    )


def test_mixed_pairs_and_markdown() -> None:
    """Count each pair once, but each flagged clean voucher only once overall."""
    vouchers = [_voucher(f"SYN-{i}") for i in range(1, 8)]
    labels = [
        ("SYN-3", "LABEL_ONLY"),
        ("SYN-1", "E01"),
        ("SYN-2", "E01"),
        ("SYN-1", "E01"),
    ]
    hit = _finding("SYN-1", "E01")
    findings = [
        _finding("SYN-2", "FINDING_ONLY"),
        _finding("SYN-4", "FINDING_ONLY"),
        _finding("SYN-4", "FINDING_ONLY"),
        _finding("SYN-5", "FINDING_ONLY"),
        _finding("SYN-4", "E01"),
        hit,
        hit.model_copy(update={"rule_id": "SYN-OTHER", "severity": "warn"}),
    ]

    result = evaluate(iter(vouchers), iter(labels), iter(findings))

    assert result == {
        "clean_vouchers": 4,
        "per_code": {
            "E01": {
                "tp": 1,
                "fp": 1,
                "fn": 1,
                "precision": 0.5,
                "recall": 0.5,
                "f1": 0.5,
                "false_positive_rate": 0.25,
            },
            "FINDING_ONLY": {
                "tp": 0,
                "fp": 3,
                "fn": 0,
                "precision": 0.0,
                "recall": None,
                "f1": 0.0,
                "false_positive_rate": 0.5,
            },
            "LABEL_ONLY": {
                "tp": 0,
                "fp": 0,
                "fn": 1,
                "precision": None,
                "recall": 0.0,
                "f1": 0.0,
                "false_positive_rate": 0.0,
            },
        },
        "overall": {
            "tp": 1,
            "fp": 4,
            "fn": 2,
            "precision": 0.2,
            "recall": 1 / 3,
            "f1": 0.25,
            "false_positive_rate": 0.5,
        },
    }
    assert list(result["per_code"]) == ["E01", "FINDING_ONLY", "LABEL_ONLY"]
    encoded = json.dumps(result, allow_nan=False)
    assert json.loads(encoded) == result
    reordered = evaluate(reversed(vouchers), reversed(labels), reversed(findings))
    assert json.dumps(reordered, allow_nan=False) == encoded
    assert render_markdown(result) == (
        "| Error code | TP | FP | FN | Precision | Recall | F1 | Clean-voucher FPR |\n"
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n"
        "| E01 | 1 | 1 | 1 | 0.500 | 0.500 | 0.500 | 0.250 |\n"
        "| FINDING_ONLY | 0 | 3 | 0 | 0.000 | null | 0.000 | 0.500 |\n"
        "| LABEL_ONLY | 0 | 0 | 1 | null | 0.000 | 0.000 | 0.000 |\n"
        "| **Overall** | 1 | 4 | 2 | 0.200 | 0.333 | 0.250 | 0.500 |\n"
    )


def test_overall_false_positive_rate_uses_union() -> None:
    """Overlapping code hits are neither summed nor limited to the largest code."""
    vouchers = [_voucher(voucher_id) for voucher_id in ("A", "B", "C", "D")]
    findings = [_finding("A", "X"), _finding("B", "Y"), _finding("A", "Y")]

    result = evaluate(vouchers, [], findings)
    assert result["per_code"]["X"]["false_positive_rate"] == 0.25
    assert result["per_code"]["Y"]["false_positive_rate"] == 0.5
    assert result["overall"]["false_positive_rate"] == 0.5

    findings.append(_finding("C", "X"))
    result = evaluate(vouchers, [], findings)
    assert result["per_code"]["X"]["false_positive_rate"] == 0.5
    assert result["per_code"]["Y"]["false_positive_rate"] == 0.5
    assert result["overall"]["false_positive_rate"] == 0.75


def test_markdown_flattens_newlines_and_escapes_backslashes() -> None:
    """Each code occupies a single table row, with literal backslashes escaped."""
    findings = [_finding("A", "A\nB"), _finding("A", r"C\D")]
    lines = render_markdown(evaluate([_voucher("A")], [], findings)).splitlines()

    assert len(lines) == 5
    assert lines[2].startswith("| A B |")
    assert lines[3].startswith(r"| C\\D |")


@pytest.mark.parametrize(("voucher_count", "fpr"), [(0, None), (2, 0.0)])
def test_no_labels_or_findings(voucher_count: int, fpr: float | None) -> None:
    """An empty code table still reports overall metrics and undefined ratios."""
    vouchers = [_voucher(f"SYN-{i}") for i in range(voucher_count)]
    assert evaluate(vouchers, [], []) == {
        "clean_vouchers": voucher_count,
        "per_code": {},
        "overall": {
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "precision": None,
            "recall": None,
            "f1": None,
            "false_positive_rate": fpr,
        },
    }


def test_no_clean_vouchers_with_labels() -> None:
    """A wrong-code finding contributes FP even with no clean vouchers."""
    result = evaluate(
        [_voucher("SYN-1")], [("SYN-1", "E01")], [_finding("SYN-1", "E02")]
    )
    assert result["clean_vouchers"] == 0
    assert result["overall"] == {
        "tp": 0,
        "fp": 1,
        "fn": 1,
        "precision": 0.0,
        "recall": 0.0,
        "f1": 0.0,
        "false_positive_rate": None,
    }
    assert all(
        row["false_positive_rate"] is None for row in result["per_code"].values()
    )


def test_out_of_batch_pairs_and_duplicate_voucher_ids() -> None:
    """Pair counts are independent of the population used for clean-voucher rates."""
    voucher = _voucher("SYN-1")
    result = evaluate([voucher, voucher], [], [_finding("SYN-2", "CUSTOM|CODE")])
    assert result["clean_vouchers"] == 1
    assert result["overall"]["fp"] == 1
    assert result["overall"]["false_positive_rate"] == 0.0
    assert result["per_code"]["CUSTOM|CODE"]["false_positive_rate"] == 0.0
    assert r"| CUSTOM\|CODE |" in render_markdown(result)


def test_seeded_generated_dataset() -> None:
    """The default rules find all injected E01-E05 pairs and no extra pairs."""
    dataset = generate(
        n_vouchers=2_000, seed=487, error_rate=0.1, error_mix=None, months=4
    )
    pack, _ = load_rule_pack()
    result = evaluate(
        dataset.vouchers, dataset.labels, run_rules(dataset.vouchers, pack)
    )

    assert list(result["per_code"]) == ["E01", "E02", "E03", "E04", "E05"]
    assert result["overall"]["tp"] == len(dataset.labels)
    voucher_ids = {voucher.voucher_id for voucher in dataset.vouchers}
    labeled_ids = {voucher_id for voucher_id, _ in dataset.labels}
    assert result["clean_vouchers"] == len(voucher_ids - labeled_ids)
    for row in [*result["per_code"].values(), result["overall"]]:
        assert row["tp"] > 0 and row["fp"] == row["fn"] == 0
        assert row["precision"] == row["recall"] == row["f1"] == 1.0
        assert row["false_positive_rate"] == 0.0
