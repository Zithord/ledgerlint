"""Isolated error injections for the synthetic voucher templates."""

from collections.abc import Mapping
from datetime import timedelta
from math import isfinite
from random import Random

from ledgerlint.models import Voucher

_DEFAULT_ERROR_CODES = ("E01", "E02", "E03", "E04", "E05")
_ERROR_CODES = (*_DEFAULT_ERROR_CODES, "E06", "E07")
_TAX_ERROR_FEN = 100
_REPEAT_WINDOW_DAYS = 31  # Match the default E06 rule parameter.


def _error_weights(
    error_mix: Mapping[str, float] | None, rate: float
) -> dict[str, float]:
    if error_mix is None:
        return dict.fromkeys(_DEFAULT_ERROR_CODES, 1.0)
    if error_mix.keys() - set(_ERROR_CODES):
        raise ValueError("error_mix supports only E01 through E07")
    if any(not isfinite(weight) or weight < 0 for weight in error_mix.values()):
        raise ValueError("error_mix weights must be finite and nonnegative")
    if rate and not any(error_mix.values()):
        raise ValueError(
            "positive error_rate requires at least one positive error_mix weight"
        )
    return {
        code: error_mix[code] for code in _ERROR_CODES if error_mix.get(code, 0) > 0
    }


def _inject_one(voucher: Voucher, code: str, invoice_no: str | None = None) -> Voucher:
    changed = voucher.model_copy(deep=True)
    # The first line is the settlement posting, not part of the tax base.
    settlement = changed.lines[0]
    if code == "E01":
        settlement.amount += 1
    elif code == "E02":
        assert changed.tax_amount is not None
        changed.tax_amount += _TAX_ERROR_FEN
        changed.lines[2].amount += _TAX_ERROR_FEN  # VAT posting
        settlement.amount += _TAX_ERROR_FEN
    elif code == "E03":
        changed.invoice_no = invoice_no
    elif code == "E04":
        changed.date = changed.date.replace(day=1) - timedelta(days=1)
    elif code == "E05":
        # Miscoding preserves the side and amount, and leaves the tax base intact.
        settlement.account_code = "6051" if settlement.direction == "D" else "6601"
    return changed


def _repeat_pairs(vouchers: list[Voucher], untaxed: list[int]) -> list[tuple[int, int]]:
    latest: dict[tuple[tuple[str, str | None], ...], int] = {}
    pairs = []
    for index in sorted(
        untaxed, key=lambda i: (vouchers[i].date, vouchers[i].voucher_id)
    ):
        voucher = vouchers[index]
        key = tuple((line.account_code, line.counterparty) for line in voucher.lines)
        previous = latest.get(key)
        if previous is not None:
            source = vouchers[previous]
            days_apart = (voucher.date - source.date).days
            same_amount = voucher.lines[0].amount == source.lines[0].amount
            if days_apart <= _REPEAT_WINDOW_DAYS and not same_amount:
                pairs.append((index, previous))
                del latest[key]  # Keep candidate pairs disjoint.
                continue
        latest[key] = index
    return pairs


def _change_untaxed_amount(voucher: Voucher, amount: int) -> Voucher:
    changed = voucher.model_copy(deep=True)
    for line in changed.lines:
        line.amount = amount
    return changed


def _inject_errors(
    vouchers: list[Voucher], budget: int, weights: dict[str, float], rng: Random
) -> tuple[list[Voucher], list[tuple[str, str]]]:
    # In the supplied templates, the same vouchers carry invoices and VAT.
    taxable: list[int] = []
    untaxed: list[int] = []
    for index, voucher in enumerate(vouchers):
        (taxable if voucher.invoice_no is not None else untaxed).append(index)
    rng.shuffle(taxable)
    rng.shuffle(untaxed)

    repeats = _repeat_pairs(vouchers, untaxed) if "E06" in weights else []
    if repeats:
        rng.shuffle(repeats)
    used_untaxed: set[int] = set()
    changes = vouchers.copy()
    labels: list[tuple[str, str]] = []
    while budget and (taxable or untaxed):
        while repeats and any(index in used_untaxed for index in repeats[-1]):
            repeats.pop()
        eligible = [
            code
            for code in weights
            if (code != "E02" or taxable)
            and (code != "E03" or (budget >= 2 and len(taxable) >= 2))
            and (code != "E06" or repeats)
            and (code != "E07" or untaxed)
        ]
        if not eligible:
            break
        peak = max(weights[code] for code in eligible)
        code = rng.choices(eligible, [weights[code] / peak for code in eligible])[0]
        if code == "E06":
            target, anchor = repeats.pop()
            untaxed.remove(target)
            untaxed.remove(anchor)  # The unlabelled source must stay clean.
            changed = _change_untaxed_amount(
                vouchers[target], vouchers[anchor].lines[0].amount
            )
            changes[target] = changed
            labels.append((changed.voucher_id, code))
            budget -= 1
            continue
        # Use up each selected index so it cannot acquire a second error.
        use_taxable = code in ("E02", "E03") or (
            code != "E07" and rng.randrange(len(taxable) + len(untaxed)) < len(taxable)
        )
        index = (taxable if use_taxable else untaxed).pop()
        if repeats and not use_taxable:
            used_untaxed.add(index)
        voucher = vouchers[index]
        invoice_no = None
        if code == "E03":
            # The source voucher also violates invoice uniqueness, although it is unchanged.
            source = vouchers[taxable.pop()]
            invoice_no = source.invoice_no
            labels.append((source.voucher_id, code))
            budget -= 1
        if code == "E07":
            amount = voucher.lines[0].amount * rng.choice((2, 3, 5, 8))
            changes[index] = _change_untaxed_amount(voucher, amount)
        else:
            changes[index] = _inject_one(voucher, code, invoice_no)
        labels.append((voucher.voucher_id, code))
        budget -= 1
    return changes, labels
