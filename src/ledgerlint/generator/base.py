"""Seeded voucher templates and JSONL dataset I/O."""

import json
from calendar import monthrange
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from math import isfinite
from pathlib import Path
from random import Random
from typing import TypeVar

from pydantic import ValidationError

from ledgerlint.generator.inject import _error_weights, _inject_errors
from ledgerlint.models import Direction, Line, Voucher

_FIRST_YEAR = 2024
_TAX_RATES_BP = (1300, 900, 600, 300)
_Row = TypeVar("_Row")


@dataclass(slots=True)
class Dataset:
    """Vouchers and their (voucher ID, error code) ground-truth pairs."""

    vouchers: list[Voucher]
    labels: list[tuple[str, str]]


def _clean_voucher(
    index: int, months: int, rng: Random, hard_negatives: bool
) -> Voucher:
    year_offset, month_offset = divmod(rng.randrange(months), 12)
    year, month = _FIRST_YEAR + year_offset, month_offset + 1
    posted = date(year, month, rng.randint(1, monthrange(year, month)[1]))
    base = rng.randint(10_000, 2_000_000)
    voucher_id = f"SYN-V-{index + 1:06d}"
    party = f"SYN-PARTY-{rng.randint(1, 20):02d}"
    template = index % 4
    invoice_no = None
    tax_rate_bp = None
    tax_amount = None

    postings: list[tuple[str, Direction, int]]
    if template in (0, 1):
        invoice_no = f"SYN-INV-{index + 1:06d}"
        tax_rate_bp = rng.choice(_TAX_RATES_BP)
        tax_amount = (base * tax_rate_bp + 5_000) // 10_000
        gross = base + tax_amount
        alternate = (index // 4) % 2
        if template == 0:
            memo = "Synthetic sale"
            postings = [
                ("1122", "D", gross),
                ("6051" if alternate else "6001", "C", base),
                ("222102", "C", tax_amount),
            ]
        else:
            memo = "Synthetic purchase"
            postings = [
                ("2202", "C", gross),
                ("1403" if alternate else "1405", "D", base),
                ("222101", "D", tax_amount),
            ]
    elif template == 2:
        rent_month = index // 4
        if hard_negatives and rent_month < months:
            year_offset, month_offset = divmod(rent_month, 12)
            year, month = _FIRST_YEAR + year_offset, month_offset + 1
            posted = date(year, month, 1)
            party, base, memo = "SYN-PARTY-RENT", 125_000, "Synthetic monthly rent"
        else:
            memo = "Synthetic expense"
        postings = [("1002", "C", base), ("6602", "D", base)]
    else:
        memo = "Synthetic payment"
        postings = [("1002", "C", base), ("2202", "D", base)]

    return Voucher(
        voucher_id=voucher_id,
        date=posted,
        period=f"{year:04d}-{month:02d}",
        invoice_no=invoice_no,
        tax_rate_bp=tax_rate_bp,
        tax_amount=tax_amount,
        lines=[
            Line(
                account_code=code,
                direction=side,
                amount=amount,
                counterparty=party,
                memo=memo,
            )
            for code, side, amount in postings
        ],
    )


def generate(
    n_vouchers: int,
    seed: int,
    error_rate: float = 0.0,
    error_mix: Mapping[str, float] | None = None,
    months: int = 12,
    *,
    hard_negatives: bool = False,
) -> Dataset:
    """Generate seeded vouchers, optionally including legitimate recurring rent."""
    if n_vouchers < 0:
        raise ValueError("n_vouchers must be nonnegative")
    if not isfinite(error_rate) or not 0 <= error_rate <= 1:
        raise ValueError("error_rate must be between 0 and 1")
    if not 1 <= months <= (date.max.year - _FIRST_YEAR + 1) * 12:
        raise ValueError("months must be a positive count within datetime's year range")

    weights = _error_weights(error_mix, error_rate)
    rng = Random(seed)
    vouchers = [
        _clean_voucher(index, months, rng, hard_negatives)
        for index in range(n_vouchers)
    ]
    budget = sum(rng.random() < error_rate for _ in vouchers) if error_rate else 0
    if budget == 0:
        return Dataset(vouchers, [])
    vouchers, labels = _inject_errors(vouchers, budget, weights, rng)
    return Dataset(vouchers, labels)


def write_dataset(dataset: Dataset, directory: str | Path) -> None:
    """Write UTF-8 vouchers.jsonl and labels.jsonl with stable LF line endings."""
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    with (path / "vouchers.jsonl").open("w", encoding="utf-8", newline="\n") as output:
        for voucher in dataset.vouchers:
            output.write(voucher.model_dump_json() + "\n")
    with (path / "labels.jsonl").open("w", encoding="utf-8", newline="\n") as output:
        for voucher_id, error_code in dataset.labels:
            row = {"voucher_id": voucher_id, "error_code": error_code}
            output.write(json.dumps(row, separators=(",", ":")) + "\n")


def _read_jsonl(path: Path, parse: Callable[[str], _Row]) -> list[_Row]:
    rows = []
    with path.open("rb") as source:
        for number, raw in enumerate(source, start=1):
            try:
                line = raw.decode("utf-8")
                if line.strip():
                    rows.append(parse(line))
            except (ValueError, KeyError, TypeError, RecursionError) as exc:
                if isinstance(exc, ValidationError):
                    error = exc.errors(include_input=False, include_url=False)[0]
                    location = ".".join(map(str, error["loc"]))
                    detail = f"{location}: {error['msg']}" if location else error["msg"]
                else:
                    detail = str(exc)
                raise ValueError(
                    f"Invalid JSONL in {path}, line {number}: {detail}"
                ) from exc
    return rows


def _parse_label(line: str) -> tuple[str, str]:
    row = json.loads(line)
    return row["voucher_id"], row["error_code"]


def read_dataset(directory: str | Path) -> Dataset:
    """Read UTF-8 voucher and label JSONL, skipping blank and whitespace-only lines."""
    path = Path(directory)
    return Dataset(
        _read_jsonl(path / "vouchers.jsonl", Voucher.model_validate_json),
        _read_jsonl(path / "labels.jsonl", _parse_label),
    )
