"""Measure rule findings against ground-truth voucher labels."""

from collections import defaultdict
from collections.abc import Iterable
from typing import TypedDict

from ledgerlint.models import Finding, Voucher


class Metrics(TypedDict):
    """Pair counts and ratios for one error code or the overall result."""

    tp: int
    fp: int
    fn: int
    precision: float | None
    recall: float | None
    f1: float | None
    false_positive_rate: float | None


class EvaluationResult(TypedDict):
    """JSON-ready metrics and the size of the clean voucher population."""

    clean_vouchers: int
    per_code: dict[str, Metrics]
    overall: Metrics


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _metrics(tp: int, fp: int, fn: int, clean_hits: int, clean_count: int) -> Metrics:
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "f1": _ratio(2 * tp, 2 * tp + fp + fn),
        "false_positive_rate": _ratio(clean_hits, clean_count),
    }


def evaluate(
    vouchers: Iterable[Voucher],
    labels: Iterable[tuple[str, str]],
    findings: Iterable[Finding],
) -> EvaluationResult:
    """Score distinct (voucher ID, code) pairs and flag rates on unlabeled vouchers."""
    clean_ids = {voucher.voucher_id for voucher in vouchers}
    expected: defaultdict[str, set[str]] = defaultdict(set)
    for voucher_id, code in labels:
        expected[code].add(voucher_id)
        clean_ids.discard(voucher_id)

    predicted: defaultdict[str, set[str]] = defaultdict(set)
    for finding in findings:
        predicted[finding.error_code].add(finding.voucher_id)

    per_code: dict[str, Metrics] = {}
    clean_flagged: set[str] = set()
    for code in sorted(expected.keys() | predicted.keys()):
        truth = expected[code]
        guesses = predicted[code]
        clean_hits = guesses & clean_ids
        clean_flagged.update(clean_hits)
        per_code[code] = _metrics(
            len(truth & guesses),
            len(guesses - truth),
            len(truth - guesses),
            len(clean_hits),
            len(clean_ids),
        )

    return {
        "clean_vouchers": len(clean_ids),
        "per_code": per_code,
        "overall": _metrics(
            sum(row["tp"] for row in per_code.values()),
            sum(row["fp"] for row in per_code.values()),
            sum(row["fn"] for row in per_code.values()),
            len(clean_flagged),
            len(clean_ids),
        ),
    }


def _format_ratio(value: float | None) -> str:
    return "null" if value is None else f"{value:.3f}"


def _markdown_row(name: str, metrics: Metrics) -> str:
    cells = (
        name,
        str(metrics["tp"]),
        str(metrics["fp"]),
        str(metrics["fn"]),
        _format_ratio(metrics["precision"]),
        _format_ratio(metrics["recall"]),
        _format_ratio(metrics["f1"]),
        _format_ratio(metrics["false_positive_rate"]),
    )
    return "| " + " | ".join(cells) + " |"


def render_markdown(result: EvaluationResult) -> str:
    """Render an evaluation table with three decimal places and literal nulls."""
    lines = [
        "| Error code | TP | FP | FN | Precision | Recall | F1 | Clean-voucher FPR |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for code, metrics in sorted(result["per_code"].items()):
        cell = " ".join(code.splitlines()).replace("\\", "\\\\").replace("|", "\\|")
        lines.append(_markdown_row(cell, metrics))
    lines.append(_markdown_row("**Overall**", result["overall"]))
    return "\n".join(lines) + "\n"
