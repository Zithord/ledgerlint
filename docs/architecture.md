# Architecture

Start with the [README diagram](../README.md#how-it-fits-together). The CLI
orchestrates local steps; the viewer consumes reports, not the database.

## From vouchers to evidence

- [`models`](../src/ledgerlint/models.py) validates voucher and line shapes and
  defines findings. Money is positive integer fen on posting lines. Models let
  an unbalanced voucher through so a rule can explain the imbalance.
- [`accounts`](../src/ledgerlint/accounts.py) provides the synthetic chart.
  [`generator`](../src/ledgerlint/generator/) builds seeded vouchers and injects
  known errors. The resulting JSONL vouchers and labels are separate files.
  `gen` writes those files; the checking commands do not edit them.
- [`rules.engine`](../src/ledgerlint/rules/engine.py) validates the
  [default YAML pack](../src/ledgerlint/rulepacks/default.yaml) and any override,
  then dispatches enabled rules in pack order. [`rules.builtin`](../src/ledgerlint/rules/builtin.py)
  registers the checks; [`rules.history`](../src/ledgerlint/rules/history.py)
  uses in-memory DuckDB to compare postings in the current input batch, not
  across stored runs. Arithmetic and amount comparisons are deterministic code.
- [`evaluation`](../src/ledgerlint/evaluation.py) compares distinct
  `(voucher_id, error_code)` finding pairs with labels. The CLI uses stored
  findings for evaluation; it does not rerun the checks.

## Snapshots and reports

[`store`](../src/ledgerlint/store.py) appends DuckDB runs and findings. It
saves a SHA-256 hash of the parsed vouchers, a SHA-256 hash of the effective
pack, the pack configuration, and tool/run metadata. Voucher and posting
order matter to the input hash; JSON whitespace and labels do not. Run IDs
and timestamps are new for each run. Keep the original vouchers and labels
outside the store to reproduce the evaluation. The store keeps two tables,
`runs` and `findings`, and does not save the original voucher batch.

`eval` checks the voucher hash before scoring. `diff` matches findings by
`(voucher_id, rule_id, error_code)`, not the score's two-field key. It reports
added and removed findings, changes to severity or details, and changes to
the input and rule pack. When findings share a key, exact matches cancel
first; remaining findings are paired deterministically. `clear --store FILE
--yes` clears the snapshots in that database; it is not secure erasure.

[`cli`](../src/ledgerlint/cli.py) emits text or JSON. The [local
viewer](viewer.md) reads only the `run`, `eval`, and `diff` JSON exports
that the user chooses. It displays the reports without recalculating amounts
or metrics and does not upload data. Chrome and Edge were verified; Firefox
was not.

## Optional qualitative checks

[`ledgerlint.llm`](../src/ledgerlint/llm/) is a Python-only path, not a CLI
step. It checks for suspected memo/account mismatches and returns advisory
warnings. Only memo, account code/name/type, counterparty, and direction
are passed to the provider. No amounts or tax fields are sent, and the LLM
never computes or verifies numbers. A malformed completion is retried once;
a transport or HTTP-envelope failure from the real provider aborts the pass.

Tests and CI use the deterministic `MockProvider` for semantic scoring and
fake transports for adapter unit tests. The opt-in `DeepSeekProvider` reads
only `DEEPSEEK_API_KEY` from the environment. Constructing and calling the
real provider is not part of the demo or benchmark.
