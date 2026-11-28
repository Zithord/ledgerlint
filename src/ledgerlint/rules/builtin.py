"""Built-in E01–E05 checks and their fixed error codes."""

from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, NonNegativeInt

from ledgerlint.accounts import get_account
from ledgerlint.models import Voucher
from ledgerlint.rules.history import (
    OutlierParams,
    RepeatParams,
    _amount_outliers,
    _Hit,
    _PostingHistory,
    _repeated_entries,
)


class NoParams(BaseModel):
    """Configuration for a rule with no parameters."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class TaxParams(BaseModel):
    """Whole-fen tax tolerance and rounding mode for E02."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    tolerance_fen: NonNegativeInt
    rounding_mode: Literal["half_up"]


RuleParams = NoParams | TaxParams | RepeatParams | OutlierParams


@dataclass(frozen=True, slots=True)
class _BuiltinRule:
    error_code: str
    params_type: type[RuleParams]
    check: Callable[[Sequence[Voucher], RuleParams], Iterator[_Hit]]


@dataclass(frozen=True, slots=True)
class _HistoryRule:
    error_code: str
    params_type: type[RuleParams]
    check: Callable[[_PostingHistory, RuleParams], Iterator[_Hit]]


def _balance(vouchers: Sequence[Voucher], params: RuleParams) -> Iterator[_Hit]:
    for voucher in vouchers:
        if not voucher.lines:
            yield _Hit(voucher.voucher_id, "Voucher has no lines.", {"line_count": 0})
            continue
        debits = sum(line.amount for line in voucher.lines if line.direction == "D")
        credits = sum(line.amount for line in voucher.lines if line.direction == "C")
        if debits != credits:
            yield _Hit(
                voucher.voucher_id,
                "Debit and credit totals differ.",
                {
                    "debit_fen": debits,
                    "credit_fen": credits,
                    "difference_fen": debits - credits,
                },
            )


def _tax(vouchers: Sequence[Voucher], params: RuleParams) -> Iterator[_Hit]:
    assert isinstance(params, TaxParams)  # The engine validates each rule's params.
    for voucher in vouchers:
        rate, actual = voucher.tax_rate_bp, voucher.tax_amount
        if rate is None or actual is None:
            continue

        account_codes = {line.account_code for line in voucher.lines}
        if "222102" in account_codes:
            vat_code, direction = "222102", "C"
            base_lines = [
                line
                for line in voucher.lines
                if line.direction == direction
                and (account := get_account(line.account_code)) is not None
                and account.type == "revenue"
            ]
        elif "222101" in account_codes:
            vat_code, direction = "222101", "D"
            base_lines = [
                line
                for line in voucher.lines
                if line.direction == direction and line.account_code != vat_code
            ]
        else:
            continue

        base_fen = sum(line.amount for line in base_lines)
        expected = (base_fen * rate + 5_000) // 10_000
        difference = actual - expected
        if abs(difference) > params.tolerance_fen:
            yield _Hit(
                voucher.voucher_id,
                "Declared tax differs from calculated tax beyond tolerance.",
                {
                    "vat_account_code": vat_code,
                    "base_account_codes": sorted(
                        {line.account_code for line in base_lines}
                    ),
                    "base_direction": direction,
                    "base_fen": base_fen,
                    "tax_rate_bp": rate,
                    "expected_tax_fen": expected,
                    "actual_tax_fen": actual,
                    "difference_fen": difference,
                    "tolerance_fen": params.tolerance_fen,
                    "rounding_mode": params.rounding_mode,
                },
            )


def _duplicates(vouchers: Sequence[Voucher], params: RuleParams) -> Iterator[_Hit]:
    by_invoice: dict[str, list[str]] = defaultdict(list)
    for voucher in vouchers:
        invoice = voucher.invoice_no
        if invoice is not None and invoice.strip():
            by_invoice[invoice].append(voucher.voucher_id)
    for ids in by_invoice.values():
        ids.sort()

    for voucher in vouchers:
        invoice = voucher.invoice_no
        if invoice is None or not invoice.strip():
            continue
        ids = by_invoice[invoice]
        if len(ids) > 1:
            yield _Hit(
                voucher.voucher_id,
                "Invoice number occurs on more than one voucher.",
                {"invoice_no": invoice, "voucher_count": len(ids), "voucher_ids": ids},
            )


def _period(vouchers: Sequence[Voucher], params: RuleParams) -> Iterator[_Hit]:
    for voucher in vouchers:
        actual_date = voucher.date.isoformat()
        actual_period = actual_date[:7]
        if actual_period != voucher.period:
            yield _Hit(
                voucher.voucher_id,
                "Voucher date is outside its declared period.",
                {
                    "date": actual_date,
                    "period": voucher.period,
                    "date_period": actual_period,
                },
            )


def _direction(vouchers: Sequence[Voucher], params: RuleParams) -> Iterator[_Hit]:
    for voucher in vouchers:
        violations = []
        for index, line in enumerate(voucher.lines):
            account = get_account(line.account_code)
            if (
                account is not None
                and account.type in ("revenue", "expense")
                and line.direction != account.normal_direction
            ):
                violations.append(
                    {
                        "line_index": index,
                        "account_code": line.account_code,
                        "account_type": account.type,
                        "actual_direction": line.direction,
                        "expected_direction": account.normal_direction,
                        "amount_fen": line.amount,
                    }
                )
        if violations:
            yield _Hit(
                voucher.voucher_id,
                "Revenue or expense posting is opposite to its normal direction.",
                {"lines": violations},
            )


BUILTIN_RULES: Mapping[str, _BuiltinRule | _HistoryRule] = MappingProxyType(
    {
        "UNBALANCED_ENTRY": _BuiltinRule("E01", NoParams, _balance),
        "TAX_MISCALC": _BuiltinRule("E02", TaxParams, _tax),
        "DUPLICATE_INVOICE": _BuiltinRule("E03", NoParams, _duplicates),
        "DATE_OUT_OF_PERIOD": _BuiltinRule("E04", NoParams, _period),
        "ACCOUNT_DIRECTION": _BuiltinRule("E05", NoParams, _direction),
        "REPEATED_ENTRY": _HistoryRule("E06", RepeatParams, _repeated_entries),
        "AMOUNT_OUTLIER": _HistoryRule("E07", OutlierParams, _amount_outliers),
    }
)
