# ledgerlint

ledgerlint checks batches of synthetic accounting vouchers for problems such as
unbalanced postings, duplicate invoices, and dates outside the declared
period. It reports which vouchers to review and why, and lets you compare
rule configurations without changing the input.

**Advisory only.** ledgerlint reads vouchers and reports findings; it never
modifies, posts, or corrects books. This is not tax or accounting advice.

## 30-second quickstart

From the root of a fresh clone, use Python 3.11 or 3.12 on your PATH.
Python 3.11 and 3.12 are tested in CI; newer versions such as 3.13 and 3.14 are not tested.
The verified install path is pip in a virtual environment; uv is optional
and is not needed. Only installation may need network access.

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
$env:Path = "$($PWD.Path)\.venv\Scripts;$env:Path"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\examples\demo.ps1
```

This runs the local demo with a process-only script execution policy, without
changing your PowerShell settings. The script also works in PowerShell 7.

**Linux or macOS**

On Debian or Ubuntu, you may need to install the `python3-venv` package.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
bash examples/demo.sh
```

**Windows Git Bash**

```bash
python -m venv .venv
. .venv/Scripts/activate
python -m pip install -e ".[dev]"
tr -d '\r' < examples/demo.sh | bash
```

The Git Bash command also works if Git checked out the script with CRLF line
endings. On all platforms the demo prints a Markdown evaluation table and the
temporary folder containing the synthetic dataset and DuckDB store. Delete
that folder when you no longer need the outputs.

## Sample evaluation

The demo runs these commands (with a new temporary directory for `$work` and
the `run_id` from the run JSON as `$run_id`):

```sh
ledgerlint gen --n 500 --seed 1 --error-rate 0.08 --out "$work/data"
ledgerlint run --data "$work/data" --store "$work/runs.duckdb" --json
ledgerlint eval --data "$work/data" --store "$work/runs.duckdb" --run "$run_id"
```

<!-- BEGIN DEMO EVALUATION -->
| Error code | TP | FP | FN | Precision | Recall | F1 | Clean-voucher FPR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| E01 | 6 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| E02 | 8 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| E03 | 12 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| E04 | 6 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| E05 | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| **Overall** | 35 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
<!-- END DEMO EVALUATION -->

The table scores findings against injected labels, not against real-world
accounting outcomes. See the [benchmark](docs/benchmark.md) for how scoring
works and what changes when opt-in checks are added.

## How it fits together

```mermaid
flowchart TD
    CLI["cli: gen / run / eval / diff / clear"]
    GEN["generator: base + inject"]
    DATA["Synthetic vouchers and labels (JSONL)"]
    MODELS["models: Line, Voucher, Finding"]
    ACCOUNTS["accounts: synthetic chart"]
    PACK["rulepacks/default.yaml + optional override"]
    ENGINE["rules.engine: load pack and run checks"]
    BUILTIN["rules.builtin: check registry"]
    HISTORY["rules.history: same-batch history"]
    STORE["store: DuckDB snapshots"]
    EVAL["evaluation: score finding pairs"]
    REPORT["run / eval / diff JSON"]
    VIEWER["viewer: local, read-only"]
    LLM["llm: optional Python-only semantic pass"]

    CLI --> GEN --> DATA
    CLI --> ENGINE --> BUILTIN --> HISTORY
    DATA --> ENGINE
    PACK --> ENGINE
    GEN --> MODELS
    ACCOUNTS --> BUILTIN
    MODELS --> ENGINE
    ENGINE --> STORE
    CLI --> STORE
    CLI --> EVAL
    DATA --> EVAL
    STORE --> EVAL
    CLI --> REPORT --> VIEWER
    MODELS -.-> LLM
    ACCOUNTS -.-> LLM
    LLM -.->|Python caller can score warnings| EVAL
```

- **Deterministic arithmetic.** Money is integer fen (1 yuan = 100 fen).
  Code performs all arithmetic checks. The optional LLM layer never computes
  or verifies numbers and is not wired into the CLI.
- **Rules as configuration.** E01–E05 are enabled by default and E01 cannot
  be disabled. E06 (`REPEATED_ENTRY`) and E07 (`AMOUNT_OUTLIER`) default to
  warnings and are disabled until enabled in an override YAML. Overrides
  may change only `enabled`, `severity`, and `params`. See the [rule
  reference](docs/rules.md).
- **Append-only snapshots.** Each successful `run` appends a DuckDB snapshot
  with input and effective rule-pack hashes. Diffs match findings on
  `(voucher_id, rule_id, error_code)`. The explicit `clear` command is an
  administrative reset, not a book edit.

## CLI and viewer

| Command | Use |
| --- | --- |
| `gen` | Generate synthetic `vouchers.jsonl` and ground-truth `labels.jsonl`. |
| `run` | Check a dataset, optionally with `--override FILE`, and save findings. |
| `eval` | Score a stored run against labels for the matching vouchers. |
| `diff` | Compare stored runs: `ledgerlint diff RUN_A RUN_B`. |
| `clear` | Remove all snapshots in the named store: `ledgerlint clear --store FILE --yes`. Both flags are required. |

`run`, `eval`, and `diff` support `--json`. They default to `runs.duckdb`
in the current directory; use `--store FILE` to select another database.
Run `ledgerlint --help` or `ledgerlint COMMAND --help` for options. To try the
viewer without installing anything, open `viewer/index.html` in Chrome or Edge
and load JSON from `viewer/sample/`; see the [viewer guide](docs/viewer.md).

## Limits

- **Synthetic data only.** Tax rates and the chart of accounts are synthetic
  configuration. Results do not claim real-world accuracy.
- E02 only checks the voucher header tax_amount against the computed value; it does not compare the VAT posting lines (222101/222102) to tax_amount.
- E06/E07 check eligible bank and VAT lines too. At the default E07 threshold,
  VAT lines accounted for most clean E07 false positives in the
  [no-injection benchmark](docs/benchmark.md). The hard-negative fixture
  covers only one recurring rent pattern.
- The viewer was verified in Chromium-based browsers only; Firefox is unverified.
- The optional semantic layer is offline in tests and CI: scoring uses only
  the deterministic `MockProvider`. The mock recognizes the injector's E05
  accounts by construction, not by learning to detect errors. On the stock
  [mock benchmark](docs/benchmark.md#optional-semantic-pass), it adds 0 true
  positives and 6 false positives. `DeepSeekProvider` reads
  `DEEPSEEK_API_KEY` only from the environment; one transport or envelope
  failure aborts a real-provider pass. The demo never calls a provider.

The snapshot store keeps two tables, `runs` and `findings`. See the
[architecture notes](docs/architecture.md) for more detail.

## Development checks

With the quickstart's dev environment on PATH:

```sh
python -m ruff check .
python -m ruff format --check .
python -m mypy src
python -m pytest
```

On Windows, if pytest cannot access its default temporary folder, pass
`--basetemp` with a dedicated directory that pytest is free to clear.

Licensed under the [MIT License](LICENSE).
