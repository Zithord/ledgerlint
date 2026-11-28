"""Same-batch posting history for the E06 and E07 advisory rules."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import groupby
from operator import itemgetter
from typing import Any

import duckdb
from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt

from ledgerlint.models import Voucher

_MAX_AMOUNT_FEN = 2**127 - 1


class RepeatParams(BaseModel):
    """Inclusive day window; zero checks only same-day repeats."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    window_days: NonNegativeInt


class OutlierParams(BaseModel):
    """Positive integer IQR multiplier and minimum number of prior postings."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    k: PositiveInt
    min_history: PositiveInt


@dataclass(frozen=True, slots=True)
class _Hit:
    voucher_id: str
    message: str
    evidence: dict[str, object]


_REPEATS = """
    WITH unique_postings AS (
        SELECT DISTINCT voucher_id, posted, party, account, amount FROM postings
    ), matches AS (
        SELECT *,
            lag(voucher_id) OVER history AS matched_id,
            lag(posted) OVER history AS matched_date
        FROM unique_postings
        WINDOW history AS (
            PARTITION BY party, account, amount ORDER BY posted, voucher_id
        )
    )
    SELECT voucher_id, posted, party, account, amount, matched_id, matched_date,
           date_diff('day', matched_date, posted) AS days_apart
    FROM matches
    WHERE days_apart <= ?
    ORDER BY voucher_id, party, account, amount
"""

_QUARTILES = """
    SELECT voucher_id, line_index, party, account, amount,
           count(*) OVER history AS history_size,
           quantile_disc(amount, 0.25) OVER history AS q1,
           quantile_disc(amount, 0.75) OVER history AS q3
    FROM postings
    WINDOW history AS (
        PARTITION BY party, account ORDER BY posted
        RANGE BETWEEN UNBOUNDED PRECEDING AND INTERVAL 1 DAY PRECEDING
    )
    QUALIFY history_size >= ?
    ORDER BY voucher_id, line_index
"""


@dataclass(frozen=True, slots=True)
class _PostingHistory:
    conn: duckdb.DuckDBPyConnection | None

    def query(self, sql: str, param: int) -> list[tuple[Any, ...]]:
        """Run a history query, or return no rows if there were no postings."""
        if self.conn is None:
            return []
        return self.conn.execute(sql, [param]).fetchall()


@contextmanager
def _posting_history(vouchers: Sequence[Voucher]) -> Iterator[_PostingHistory]:
    rows = []
    for voucher in vouchers:
        for index, line in enumerate(voucher.lines):
            if line.counterparty is None:
                continue
            if line.amount > _MAX_AMOUNT_FEN:
                raise ValueError(
                    f"History rules support at most {_MAX_AMOUNT_FEN} fen per line; "
                    f"voucher {voucher.voucher_id!r}, line index {index} exceeds that limit."
                )
            rows.append(
                (
                    voucher.voucher_id,
                    voucher.date,
                    index,
                    line.counterparty,
                    line.account_code,
                    str(line.amount),
                )
            )
    if not rows:
        yield _PostingHistory(None)
        return
    with duckdb.connect(":memory:", config={"temp_directory": ""}) as conn:
        # Bind as text before casting so DuckDB's Python bridge cannot choose DOUBLE.
        conn.execute(
            """
            CREATE TABLE postings AS
            SELECT unnest(?::VARCHAR[]) AS voucher_id, unnest(?::DATE[]) AS posted,
                   unnest(?::BIGINT[]) AS line_index, unnest(?::VARCHAR[]) AS party,
                   unnest(?::VARCHAR[]) AS account,
                   CAST(unnest(?::VARCHAR[]) AS HUGEINT) AS amount
            """,
            list(zip(*rows)),
        )
        yield _PostingHistory(conn)


def _repeated_entries(history: _PostingHistory, params: BaseModel) -> Iterator[_Hit]:
    assert isinstance(params, RepeatParams)
    for voucher_id, rows in groupby(
        history.query(_REPEATS, params.window_days), key=itemgetter(0)
    ):
        yield _Hit(
            voucher_id,
            "Posting matches an earlier voucher within the repeat window.",
            {
                "window_days": params.window_days,
                "matches": [
                    {
                        "date": posted.isoformat(),
                        "counterparty": party,
                        "account_code": account,
                        "amount_fen": amount,
                        "matched_voucher_id": matched_id,
                        "matched_date": matched_date.isoformat(),
                        "days_apart": days_apart,
                    }
                    for _, posted, party, account, amount, matched_id, matched_date, days_apart in rows
                ],
            },
        )


def _amount_outliers(history: _PostingHistory, params: BaseModel) -> Iterator[_Hit]:
    assert isinstance(params, OutlierParams)
    for voucher_id, rows in groupby(
        history.query(_QUARTILES, params.min_history), key=itemgetter(0)
    ):
        outliers = []
        for _, index, party, account, amount, size, q1, q3 in rows:
            iqr = q3 - q1
            low, high = q1 - params.k * iqr, q3 + params.k * iqr
            if not low <= amount <= high:
                outliers.append(
                    {
                        "line_index": index,
                        "counterparty": party,
                        "account_code": account,
                        "amount_fen": amount,
                        "history_size": size,
                        "q1_fen": q1,
                        "q3_fen": q3,
                        "iqr_fen": iqr,
                        "lower_fence_fen": low,
                        "upper_fence_fen": high,
                    }
                )
        if outliers:
            yield _Hit(
                voucher_id,
                "Posting amount falls outside the historical IQR fences.",
                {"k": params.k, "min_history": params.min_history, "lines": outliers},
            )
