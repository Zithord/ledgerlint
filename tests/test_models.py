"""Tests for voucher and finding shapes and the synthetic account chart."""

from datetime import date

import pytest
from pydantic import ValidationError

from ledgerlint.accounts import (
    CHART_OF_ACCOUNTS,
    Account,
    get_account,
    is_known_account,
)
from ledgerlint.models import Finding, Line, Voucher


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("account_code", 1001),
        ("direction", "debit"),
        ("amount", 0),
        ("amount", -1),
        ("amount", "100"),
        ("amount", True),
        ("counterparty", 1),
        ("memo", None),
    ],
)
def test_line_rejects_invalid_shape(field: str, value: object) -> None:
    """Invalid line fields raise a Pydantic validation error."""
    data: dict[str, object] = {
        "account_code": "1001",
        "direction": "D",
        "amount": 100,
        "memo": "Synthetic line",
    }
    data[field] = value

    with pytest.raises(ValidationError) as exc:
        Line.model_validate(data)

    assert exc.value.errors()[0]["loc"] == (field,)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("date", "2026-02-30"),
        ("period", "26-04"),
        ("period", "2026-4"),
        ("period", "2026-00"),
        ("period", "2026-13"),
        ("period", "2026-04-01"),
        ("period", "2026-04\n"),
        ("invoice_no", 123),
        ("tax_rate_bp", True),
        ("tax_rate_bp", -1),
        ("tax_rate_bp", 10_001),
        ("tax_amount", "130"),
        ("tax_amount", -1),
        ("lines", None),
    ],
)
def test_voucher_rejects_invalid_shape(field: str, value: object) -> None:
    """Invalid voucher fields raise a Pydantic validation error."""
    data: dict[str, object] = {
        "voucher_id": "synthetic-001",
        "date": date(2026, 4, 1),
        "period": "2026-04",
        "lines": [],
    }
    data[field] = value

    with pytest.raises(ValidationError) as exc:
        Voucher.model_validate(data)

    assert exc.value.errors()[0]["loc"] == (field,)


@pytest.mark.parametrize("rate", [0, 10_000])
def test_voucher_accepts_tax_boundaries(rate: int) -> None:
    """Both rate endpoints and a zero tax amount are valid."""
    voucher = Voucher(
        voucher_id="synthetic-tax",
        date=date(2026, 4, 1),
        period="2026-04",
        lines=[],
        tax_rate_bp=rate,
        tax_amount=0,
    )
    assert (voucher.tax_rate_bp, voucher.tax_amount) == (rate, 0)


def test_voucher_validates_nested_line() -> None:
    """Voucher validation also rejects malformed nested lines."""
    with pytest.raises(ValidationError) as exc:
        Voucher.model_validate(
            {
                "voucher_id": "synthetic-nested",
                "date": date(2026, 4, 1),
                "period": "2026-04",
                "lines": [{"account_code": "1001", "direction": "D", "memo": ""}],
            }
        )

    assert exc.value.errors()[0]["loc"] == ("lines", 0, "amount")


def test_voucher_json_round_trip() -> None:
    """JSON round-trips dates, integer money, optional fields, and lines."""
    voucher = Voucher(
        voucher_id="synthetic-json",
        date=date(2026, 4, 1),
        period="2026-04",
        invoice_no="synthetic-invoice",
        tax_rate_bp=1300,
        tax_amount=130,
        lines=[
            Line(
                account_code="1001",
                direction="D",
                amount=1130,
                counterparty="synthetic-counterparty",
                memo="Synthetic receipt",
            ),
            Line(
                account_code="6001", direction="C", amount=1000, memo="Synthetic sale"
            ),
            Line(
                account_code="222102", direction="C", amount=130, memo="Synthetic VAT"
            ),
        ],
    )

    restored = Voucher.model_validate_json(voucher.model_dump_json())

    assert restored == voucher
    assert type(restored.date) is date
    assert type(restored.tax_amount) is int
    assert all(type(line.amount) is int for line in restored.lines)
    assert restored.lines[1].counterparty is None


@pytest.mark.parametrize("line_count", [0, 1, 2])
def test_voucher_allows_invalid_accounting(line_count: int) -> None:
    """Line counts, balance, account membership, and dates are left to rules."""
    lines = [Line(account_code="unknown", direction="D", amount=100, memo="")]
    lines.append(Line(account_code="6001", direction="C", amount=90, memo=""))
    voucher = Voucher(
        voucher_id="synthetic-rule-input",
        date=date(2026, 5, 1),
        period="2026-04",
        lines=lines[:line_count],
    )

    assert voucher.lines == lines[:line_count]
    assert voucher.invoice_no is voucher.tax_rate_bp is voucher.tax_amount is None
    if line_count:
        debit = sum(line.amount for line in voucher.lines if line.direction == "D")
        credit = sum(line.amount for line in voucher.lines if line.direction == "C")
        assert debit != credit


def test_finding_accepts_evidence() -> None:
    """A finding preserves structured evidence with string keys."""
    evidence = {"line_amounts": [100, 90], "counterparty": None}
    finding = Finding(
        voucher_id="synthetic-finding",
        rule_id="synthetic-rule",
        error_code="SYNTHETIC",
        severity="warn",
        message="Synthetic finding",
        evidence=evidence,
    )

    assert finding.evidence == evidence


@pytest.mark.parametrize(
    ("field", "value"), [("severity", "info"), ("evidence", []), ("evidence", {1: 100})]
)
def test_finding_rejects_invalid_shape(field: str, value: object) -> None:
    """Findings restrict severity and require a string-keyed evidence dictionary."""
    data: dict[str, object] = {
        "voucher_id": "synthetic-finding",
        "rule_id": "synthetic-rule",
        "error_code": "SYNTHETIC",
        "severity": "error",
        "message": "Synthetic finding",
        "evidence": {},
    }
    data[field] = value

    with pytest.raises(ValidationError) as exc:
        Finding.model_validate(data)

    assert exc.value.errors()[0]["loc"][0] == field


def test_account_lookup() -> None:
    """Account codes look up typed records or return no match."""
    assert get_account("1001") == Account("1001", "Cash", "asset", "D")
    assert get_account("222102") == Account("222102", "Output VAT", "liability", "C")
    assert get_account("1602") == Account(
        "1602", "Accumulated Depreciation", "asset", "C"
    )
    assert is_known_account("1001")
    assert get_account("unknown") is None
    assert not is_known_account(" 1001 ")


def test_chart_contains_required_accounts() -> None:
    """The chart has 25 unique codes and includes the required accounts."""
    assert len(CHART_OF_ACCOUNTS) == 25
    assert all(code == account.code for code, account in CHART_OF_ACCOUNTS.items())
    assert {account.type for account in CHART_OF_ACCOUNTS.values()} == {
        "asset",
        "liability",
        "equity",
        "revenue",
        "expense",
    }
    assert {account.name for account in CHART_OF_ACCOUNTS.values()} >= {
        "Cash",
        "Bank",
        "Accounts Receivable",
        "Inventory",
        "Input VAT",
        "Accounts Payable",
        "Output VAT",
        "Main Revenue",
        "Cost of Goods Sold",
        "Admin Expense",
        "Sales Expense",
    }


def test_chart_normal_directions() -> None:
    """Every account follows its type's normal direction unless listed as contra."""
    normal_directions = {
        "asset": "D",
        "expense": "D",
        "liability": "C",
        "equity": "C",
        "revenue": "C",
    }
    contra_accounts = {"1602": "C"}  # Accumulated Depreciation
    assert contra_accounts.keys() <= CHART_OF_ACCOUNTS.keys()

    for code, account in CHART_OF_ACCOUNTS.items():
        expected = contra_accounts.get(code, normal_directions[account.type])
        assert account.normal_direction == expected, (
            f"{code} {account.name}: expected {expected}, got {account.normal_direction}"
        )
