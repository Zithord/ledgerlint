# Synthetic benchmark

The benchmark checks how findings line up with the generator's labels. It
validates the benchmark plumbing and shows where rules disagree with these
fixtures. It does not measure accuracy on real vouchers or justify using
the synthetic tax rates for accounting.

## Default CLI run

The [quickstart demo and its exact commands](../README.md#sample-evaluation)
produce the default-pack table. `eval` compares distinct
`(voucher_id, error_code)` pairs: matches are true positives (TP), extra
findings are false positives (FP), and missed labels are false negatives
(FN). An extra code on a voucher labelled for another code is still a
pair-level FP.

Clean-voucher FPR instead measures the fraction of vouchers with no labels
that were flagged, by the row's code or by any code for the overall row.
Overall precision, recall, and F1 use summed pair counts. A ratio whose
denominator is zero is `null`. Rate and count results are deterministic for
these fixtures; snapshots still have distinct run IDs and timestamps.

The E01–E05 scores of 1.000 come from generator templates and rules that
share the same assumptions. They show that the pipeline is internally
consistent, not that these rules avoid false positives on real vouchers
or data shaped differently from the templates.

## Opt-in history checks on clean data

The history rules see bank and VAT postings as well as other lines with
counterparties. To separate false alarms from injections, run this exact
command from the repository root in Bash with the quickstart environment.
It uses the Python API because the CLI does not expose the rent switch.

```bash
python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory

from ledgerlint.evaluation import evaluate, render_markdown
from ledgerlint.generator import generate
from ledgerlint.rules.engine import load_rule_pack, run_rules

with TemporaryDirectory() as temp:
    override = Path(temp) / "override.yaml"
    override.write_text(
        "rules:\n"
        "  - id: REPEATED_ENTRY\n"
        "    enabled: true\n"
        "    params: {window_days: 31}\n"
        "  - id: AMOUNT_OUTLIER\n"
        "    enabled: true\n"
        "    params: {k: 2, min_history: 8}\n",
        encoding="utf-8",
    )
    pack, _ = load_rule_pack(override_path=override)
    for rent in (False, True):
        data = generate(
            n_vouchers=1200, seed=487, error_rate=0, error_mix=None,
            months=12, hard_negatives=rent,
        )
        findings = run_rules(data.vouchers, pack)
        result = evaluate(data.vouchers, data.labels, findings)
        print(f"Rent enabled: {rent}; clean vouchers: {result['clean_vouchers']}")
        print(render_markdown(result), end="")
        vat_only = sum(
            all(line["account_code"] in {"222101", "222102"}
                for line in finding.evidence["lines"])
            for finding in findings if finding.error_code == "E07"
        )
        print(f"E07 flagged vouchers with only VAT lines in evidence: {vat_only}")
PY
```

With rent **off**, the tool reports:

| Error code | TP | FP | FN | Precision | Recall | F1 | Clean-voucher FPR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| E07 | 0 | 17 | 0 | 0.000 | null | 0.000 | 0.014 |
| **Overall** | 0 | 17 | 0 | 0.000 | null | 0.000 | 0.014 |

At `k=2`, 11 of the 17 E07 false positives had only VAT lines in their
evidence. With rent **on**, the tool reports:

| Error code | TP | FP | FN | Precision | Recall | F1 | Clean-voucher FPR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| E06 | 0 | 11 | 0 | 0.000 | null | 0.000 | 0.009 |
| E07 | 0 | 18 | 0 | 0.000 | null | 0.000 | 0.015 |
| **Overall** | 0 | 29 | 0 | 0.000 | null | 0.000 | 0.024 |

The hard-negative fixture covers a single legitimate recurring rent
pattern, not the range of reasons postings might recur.

## Optional semantic pass

The accepted mock fixture prints both **Stock** (unchanged generator output)
and **Stress** (some already miscoded postings moved to their wrong account's
normal side). Run this exact command with the quickstart's dev dependencies:

```sh
python -m pytest -o 'addopts=' -s tests/test_llm.py::test_seeded_evaluation
```

Both use 120 vouchers, seed 487, error rate 0.25, four months, the default
error mix and rule pack, no hard negatives, and mock temperature 0.0.
The fixture configures false alarms for `SYN-PARTY-01` and malformed
replies for `SYN-PARTY-02`. The stock output shows:

| Stock configuration | TP | FP | FN |
| --- | ---: | ---: | ---: |
| Rules only | 34 | 0 | 0 |
| Rules + mock | 34 | 6 | 0 |
| Added by mock | 0 | 6 | 0 |

The mock flags exactly the injector's miscoding accounts for synthetic
memos, so its E05 gains in the stress case are by construction. They show
that the semantic warnings reach the evaluator, not detection ability.
The false-positive count includes parse warnings that cannot match an
injected label. Neither run uses a real provider or an API key.
