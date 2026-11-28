"""Shape validation for synthetic accounting vouchers and findings."""

import datetime as dt
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

Direction = Literal["D", "C"]
Severity = Literal["error", "warn"]


class Line(BaseModel):
    """One debit or credit line with a positive amount in fen."""

    account_code: str
    direction: Direction
    amount: Annotated[int, Field(strict=True, gt=0)]
    counterparty: str | None = None
    memo: str


class Voucher(BaseModel):
    """A voucher whose accounting correctness is checked separately."""

    voucher_id: str
    date: Annotated[dt.date, Field(strict=True)]
    period: Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
    invoice_no: str | None = None
    tax_rate_bp: Annotated[int, Field(strict=True, ge=0, le=10_000)] | None = None
    tax_amount: Annotated[int, Field(strict=True, ge=0)] | None = None
    lines: list[Line]


class Finding(BaseModel):
    """A rule result for a voucher, with evidence keyed by name."""

    voucher_id: str
    rule_id: str
    error_code: str
    severity: Severity
    message: str
    evidence: dict[str, Any]
