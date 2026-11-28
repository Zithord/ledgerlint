"""Verify generated ledgers without depending on the rule engine or injector logic."""

import json
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from ledgerlint.accounts import CHART_OF_ACCOUNTS
from ledgerlint.generator import Dataset, generate, read_dataset, write_dataset

_ERROR_CODES = ("E01", "E02", "E03", "E04", "E05")


def _check(dataset: Dataset, *, tax_tolerance: int = 1) -> set[tuple[str, str]]:
    invoices = Counter(
        v.invoice_no for v in dataset.vouchers if v.invoice_no is not None
    )
    errors: set[tuple[str, str]] = set()
    for voucher in dataset.vouchers:
        codes = set()
        totals = Counter[str]()
        for line in voucher.lines:
            assert type(line.amount) is int and line.amount > 0
            totals[line.direction] += line.amount
            account = CHART_OF_ACCOUNTS[line.account_code]
            if (
                account.type in ("revenue", "expense")
                and account.normal_direction != line.direction
            ):
                codes.add("E05")
        if totals["D"] != totals["C"]:
            codes.add("E01")
        if voucher.invoice_no is not None and invoices[voucher.invoice_no] > 1:
            codes.add("E03")
        if voucher.date.isoformat()[:7] != voucher.period:
            codes.add("E04")

        vat = [
            line for line in voucher.lines if line.account_code in ("222101", "222102")
        ]
        if vat:
            (posting,) = vat
            _, base_line, vat_line = voucher.lines
            assert vat_line == posting
            base_codes, side = (
                ({"6001", "6051"}, "C")
                if posting.account_code == "222102"
                else ({"1403", "1405"}, "D")
            )
            assert base_line.account_code in base_codes
            assert base_line.direction == posting.direction == side
            assert voucher.tax_rate_bp is not None and voucher.tax_rate_bp in (
                1300,
                900,
                600,
                300,
            )
            assert posting.amount == voucher.tax_amount
            assert voucher.invoice_no is not None
            base = base_line.amount
            expected_tax = (Decimal(base) * voucher.tax_rate_bp / 10_000).quantize(
                Decimal(1), rounding=ROUND_HALF_UP
            )
            if abs(posting.amount - expected_tax) > tax_tolerance:
                codes.add("E02")
        else:
            assert (
                voucher.tax_amount is voucher.tax_rate_bp is voucher.invoice_no is None
            )
        errors.update((voucher.voucher_id, code) for code in codes)
    return errors


def test_clean_ledgers() -> None:
    """All four templates, multiple months, and half-fen ties pass independently."""
    dataset = generate(1000, seed=112, error_rate=0, months=15)
    assert len(dataset.vouchers) == 1000
    assert len({v.voucher_id for v in dataset.vouchers}) == 1000
    assert dataset.labels == []
    assert _check(dataset, tax_tolerance=0) == set()
    assert {v.lines[0].memo for v in dataset.vouchers} == {
        "Synthetic sale",
        "Synthetic purchase",
        "Synthetic expense",
        "Synthetic payment",
    }
    assert len({v.period for v in dataset.vouchers}) == 15
    assert {v.tax_rate_bp for v in dataset.vouchers} == {None, 1300, 900, 600, 300}
    assert {
        v.lines[1].account_code for v in dataset.vouchers if v.tax_rate_bp is not None
    } == {"6001", "6051", "1403", "1405"}

    ties = []
    for voucher in dataset.vouchers:
        if voucher.tax_rate_bp is not None:
            base = voucher.lines[1].amount
            numerator = base * voucher.tax_rate_bp
            if numerator % 10_000 == 5_000:
                ties.append(voucher)
                assert voucher.tax_amount == numerator // 10_000 + 1
    assert ties


def test_mixed_errors() -> None:
    """The seeded label count is near ten percent and exactly matches independent findings."""
    n_vouchers = 2000
    dataset = generate(n_vouchers, seed=487, error_rate=0.1, months=4)
    assert 170 <= len(dataset.labels) <= 230
    assert {code for _, code in dataset.labels} == set(_ERROR_CODES)
    assert len({voucher_id for voucher_id, _ in dataset.labels}) == len(dataset.labels)
    assert set(dataset.labels) == _check(dataset)


@pytest.mark.parametrize("code", _ERROR_CODES)
def test_isolated_injector(code: str) -> None:
    """Each injector is isolated, preserves order, and edits only eligible vouchers."""
    clean = generate(60, seed=45, months=1)
    injected = generate(60, seed=45, months=1, error_rate=1, error_mix={code: 1})
    expected_count = 30 if code in ("E02", "E03") else 60
    assert len(injected.labels) == expected_count
    assert {label_code for _, label_code in injected.labels} == {code}
    assert set(injected.labels) == _check(injected)
    changed = set()
    for before, after in zip(clean.vouchers, injected.vouchers, strict=True):
        assert before.voucher_id == after.voucher_id
        if before != after:
            changed.add(after.voucher_id)
    labeled = {voucher_id for voucher_id, _ in injected.labels}
    if code == "E03":
        assert len(changed) == expected_count // 2
        assert changed < labeled
        invoices = Counter(
            v.invoice_no for v in injected.vouchers if v.invoice_no is not None
        )
        assert set(invoices.values()) == {2}
    else:
        assert changed == labeled


def test_duplicate_needs_two_invoice_bearers_and_budget_slots() -> None:
    """A duplicate-only request cannot use a partial pair."""
    assert generate(1, seed=9, error_rate=1, error_mix={"E03": 1}).labels == []
    assert len(generate(2, seed=4, error_rate=0.5, error_mix={"E01": 1}).labels) == 1
    assert generate(2, seed=4, error_rate=0.5, error_mix={"E03": 1}).labels == []
    dataset = generate(6, seed=9, error_rate=1, error_mix={"E03": 1})
    assert len(dataset.labels) == 4
    assert set(dataset.labels) == _check(dataset)


def test_jsonl_determinism_and_round_trip(tmp_path: Path) -> None:
    """Voucher and label bytes are reproducible and preserve strict dates and order."""
    mix = {"E02": 2, "E03": 1, "E05": 3, "E04": 0}
    original = generate(100, seed=21, error_rate=0.2, error_mix=mix)
    repeated = generate(
        100, seed=21, error_rate=0.2, error_mix=dict(reversed(tuple(mix.items())))
    )
    assert original == repeated
    assert {code for _, code in original.labels} <= {"E02", "E03", "E05"}
    assert original != generate(100, seed=22, error_rate=0.2, error_mix=mix)
    write_dataset(original, tmp_path / "a")
    write_dataset(repeated, str(tmp_path / "b"))
    for file in ("vouchers.jsonl", "labels.jsonl"):
        actual = (tmp_path / "a" / file).read_bytes()
        assert actual == (tmp_path / "b" / file).read_bytes()
        assert actual.endswith(b"\n") and b"\r" not in actual
    label_rows = (
        (tmp_path / "a" / "labels.jsonl").read_text(encoding="utf-8").splitlines()
    )
    assert [json.loads(row) for row in label_rows] == [
        {"voucher_id": voucher_id, "error_code": code}
        for voucher_id, code in original.labels
    ]
    assert read_dataset(str(tmp_path / "a")) == original


def test_empty_dataset(tmp_path: Path) -> None:
    """Empty datasets round-trip as two empty JSONL files."""
    empty = generate(0, seed=23, error_mix={})
    write_dataset(empty, tmp_path)
    assert (tmp_path / "vouchers.jsonl").read_bytes() == b""
    assert (tmp_path / "labels.jsonl").read_bytes() == b""
    assert read_dataset(tmp_path) == empty == Dataset([], [])


def test_read_dataset_skips_blank_lines_in_both_files(tmp_path: Path) -> None:
    """Blank rows at the start, between records, and at the end are ignored."""
    dataset = generate(8, seed=23, error_rate=1, error_mix={"E01": 1})
    assert dataset.labels
    write_dataset(dataset, tmp_path)
    for name in ("vouchers.jsonl", "labels.jsonl"):
        path = tmp_path / name
        records = path.read_bytes().splitlines(keepends=True)
        path.write_bytes(b"\r\n" + " \t\u2003\r\n".encode().join(records) + b" \t\n\n")
    assert read_dataset(tmp_path) == dataset


@pytest.mark.parametrize(
    ("name", "invalid"),
    [
        ("vouchers.jsonl", b"{"),
        ("vouchers.jsonl", b"{}"),
        ("vouchers.jsonl", b'{"voucher_id":["synthetic-invalid-input"]}'),
        ("labels.jsonl", b"{"),
        ("labels.jsonl", b"{}"),
        ("labels.jsonl", b"[]"),
        ("labels.jsonl", b"\xff"),
    ],
)
def test_read_dataset_error_names_file_and_physical_line(
    tmp_path: Path, name: str, invalid: bytes
) -> None:
    """Parse failures name the input file and count preceding blank lines."""
    write_dataset(Dataset([], []), tmp_path)
    path = tmp_path / name
    path.write_bytes(b"\n \t\n" + invalid + b"\n")
    with pytest.raises(ValueError) as error:
        read_dataset(tmp_path)
    assert f"{path}, line 3:" in str(error.value)
    assert "synthetic-invalid-input" not in str(error.value)


@pytest.mark.parametrize(
    ("n_vouchers", "error_rate", "error_mix", "months", "message"),
    [
        (-1, 0, None, 1, "n_vouchers"),
        (1, -0.1, None, 1, "error_rate"),
        (1, 1.1, None, 1, "error_rate"),
        (1, float("nan"), None, 1, "error_rate"),
        (1, 0, None, 0, "months"),
        (1, 0, None, 100_000, "months"),
        (1, 1, {"E08": 1}, 1, "E01 through E07"),
        (1, 1, {"E01": -1}, 1, "nonnegative"),
        (1, 1, {"E01": float("inf")}, 1, "finite"),
        (1, 1, {"E01": 0}, 1, "positive error_mix weight"),
    ],
)
def test_invalid_configuration(
    n_vouchers: int,
    error_rate: float,
    error_mix: dict[str, float] | None,
    months: int,
    message: str,
) -> None:
    """Invalid parameters fail clearly instead of silently changing generation."""
    with pytest.raises(ValueError, match=message):
        generate(
            n_vouchers,
            seed=1,
            error_rate=error_rate,
            error_mix=error_mix,
            months=months,
        )
