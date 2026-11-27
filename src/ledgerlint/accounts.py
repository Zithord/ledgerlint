"""A small synthetic chart of accounts for sample vouchers."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

from ledgerlint.models import Direction

AccountType = Literal["asset", "liability", "equity", "revenue", "expense"]


@dataclass(frozen=True, slots=True)
class Account:
    """A synthetic account and its normal debit or credit balance."""

    code: str
    name: str
    type: AccountType
    normal_direction: Direction


CHART_OF_ACCOUNTS: Final[Mapping[str, Account]] = MappingProxyType(
    {
        account.code: account
        for account in (
            Account("1001", "Cash", "asset", "D"),
            Account("1002", "Bank", "asset", "D"),
            Account("1121", "Notes Receivable", "asset", "D"),
            Account("1122", "Accounts Receivable", "asset", "D"),
            Account("1123", "Prepayments", "asset", "D"),
            Account("1221", "Other Receivables", "asset", "D"),
            Account("1403", "Raw Materials", "asset", "D"),
            Account("1405", "Inventory", "asset", "D"),
            Account("1601", "Fixed Assets", "asset", "D"),
            Account("1602", "Accumulated Depreciation", "asset", "C"),
            Account("222101", "Input VAT", "asset", "D"),
            Account("2001", "Short-Term Borrowings", "liability", "C"),
            Account("2201", "Notes Payable", "liability", "C"),
            Account("2202", "Accounts Payable", "liability", "C"),
            Account("2211", "Salaries Payable", "liability", "C"),
            Account("222102", "Output VAT", "liability", "C"),
            Account("2241", "Other Payables", "liability", "C"),
            Account("4001", "Paid-In Capital", "equity", "C"),
            Account("4104", "Retained Earnings", "equity", "C"),
            Account("6001", "Main Revenue", "revenue", "C"),
            Account("6051", "Other Revenue", "revenue", "C"),
            Account("6401", "Cost of Goods Sold", "expense", "D"),
            Account("6601", "Sales Expense", "expense", "D"),
            Account("6602", "Admin Expense", "expense", "D"),
            Account("6603", "Finance Expense", "expense", "D"),
        )
    }
)


def get_account(code: str) -> Account | None:
    """Return the account with this exact code, or None if it is unknown."""
    return CHART_OF_ACCOUNTS.get(code)


def is_known_account(code: str) -> bool:
    """Return whether the chart contains this exact account code."""
    return code in CHART_OF_ACCOUNTS
