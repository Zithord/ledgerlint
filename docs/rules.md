# Rules

This table is generated from [`default.yaml`](../src/ledgerlint/rulepacks/default.yaml)
in execution order. An empty parameter object means the rule has no knobs.
After editing the pack, run `python tests/test_docs.py` from the repository
root with the dev environment installed. `pytest tests/test_docs.py` checks
the table against a fresh generation.

<!-- BEGIN RULE DEFAULTS -->
Pack version: `1`.

| Rule ID | Error code | Enabled | Severity | Parameters |
| --- | --- | --- | --- | --- |
| `UNBALANCED_ENTRY` | `E01` | `true` | `error` | `{}` |
| `TAX_MISCALC` | `E02` | `true` | `error` | `{"rounding_mode": "half_up", "tolerance_fen": 1}` |
| `DUPLICATE_INVOICE` | `E03` | `true` | `error` | `{}` |
| `DATE_OUT_OF_PERIOD` | `E04` | `true` | `error` | `{}` |
| `ACCOUNT_DIRECTION` | `E05` | `true` | `error` | `{}` |
| `REPEATED_ENTRY` | `E06` | `false` | `warn` | `{"window_days": 31}` |
| `AMOUNT_OUTLIER` | `E07` | `false` | `warn` | `{"k": 2, "min_history": 8}` |
<!-- END RULE DEFAULTS -->

## What the checks mean

- **E01 (balance):** compares the sum of all debit amounts with the sum of
  all credit amounts and flags vouchers with no lines. This rule must be
  present and cannot be disabled.
- **E02 (tax):** compares declared tax with an integer-fen, half-up
  calculation, allowing the configured tolerance. It needs both tax fields
  and a recognized VAT account. For output VAT (`222102`), only credits to
  revenue accounts in the shipped chart count toward the base; accounts
  outside that chart never count toward the output VAT base. For input VAT
  (`222101`), every debit other than a `222101` posting counts toward the
  taxable base, so combining a purchase with an unrelated debit (for example,
  a bank fee) can cause the voucher to be flagged. If both VAT accounts occur,
  the output calculation takes precedence. Evidence includes
  the base account codes, total base in fen, and tax amounts compared. Rates
  are synthetic configuration; this check does not validate statutory rates
  or compare calculated tax with the VAT posting itself.
- **E03 (invoice):** flags each voucher sharing an invoice number within the
  batch, including duplicates across periods. Null, empty, and whitespace-only
  numbers are ignored; other numbers are compared as provided.
- **E04 (period):** compares the date's calendar year and month with the declared period.
- **E05 (direction):** flags a known revenue or expense account posted
  opposite to its normal direction. It does not infer reversal intent or
  judge whether the memo matches the account.
- **E06 (repeat):** matches a counterparty, account, and exact amount against
  another voucher in an inclusive day window; zero means same-day only.
  Voucher ID is a deterministic tie-breaker for a shared date.
- **E07 (outlier):** uses discrete quartiles from postings to the same
  counterparty and account on strictly earlier dates. It flags amounts outside
  the inclusive IQR fences once there is enough history. A zero IQR can
  flag legitimate variation.

The history rules skip lines without a counterparty. They include bank and
VAT lines and do not partition history by debit/credit direction. Findings
are leads to review, not instructions to change postings.

With a history rule enabled, eligible lines must not exceed `2**127 - 1`
fen (DuckDB's signed 128-bit integer limit). Larger eligible amounts raise a
`ValueError` before DuckDB is called. This limit does not apply to the default
pack.

## Opt in to the history rules

Save this as `override.yaml` in a working directory for your demo outputs:

```yaml
rules:
  - id: REPEATED_ENTRY
    enabled: true
  - id: AMOUNT_OUTLIER
    enabled: true
    params:
      k: 4
```

Use `ledgerlint run --data data --store runs.duckdb --override override.yaml`
in that directory after generating the data. An override selects an existing
rule by `id` and can change only `enabled`, `severity`, and `params`. It
cannot add rules or change error codes. Omitted fields and parameter keys
retain their defaults; parameter types and ranges are validated.
