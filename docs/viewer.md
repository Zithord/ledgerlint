# Local report viewer

`viewer/` is a single-page viewer for the JSON that the ledgerlint CLI writes. Use it to browse a run's findings, an evaluation table, and the diff between two runs. It is plain HTML, CSS, and JavaScript: no build step, framework, CDN, server, or network requests.

> **Advisory only — this viewer does not modify books.** It reads files you choose and shows them. It cannot edit vouchers, correct or post entries, or upload data. It has no export.

## Opening it

1. Open `viewer/index.html` in a current Chrome or Edge. Double-clicking the file is enough because the viewer works from a `file://` URL. It uses only standard web APIs, so Firefox should work as well, but it has not been verified there.
2. Load one or more JSON files by either method:
   - Click **Choose JSON files** and pick files. You can select several at once.
   - Drag files from your file manager and drop them anywhere on the page.
3. The viewer detects each file's kind from its top-level keys (the `--json` output of `ledgerlint run`, `eval` and `diff`; see [Producing the JSON files with the CLI](#producing-the-json-files-with-the-cli)). Under the picker it lists each file with the kind it detected (`run (findings)`, `evaluation`, or `run diff`). It then switches to the view for the last file that loaded.

The viewer holds one document of each kind. Loading a new run replaces the current run, and the same applies to evaluations and diffs. Nothing is saved: reloading the page clears everything.

If a file is empty, is not valid JSON, is valid JSON but not a ledgerlint document, or is a ledgerlint document that breaks the contract, a red message under the picker names the file and the problem. Documents that already loaded stay loaded.

To try every view, load the files in `viewer/sample/`.

## Producing the JSON files with the CLI

Keep the store and generated datasets outside the repository, for example in a temporary directory. Commands are for a POSIX shell. In PowerShell, set the variables with `$A = ...` and use `$A` in the same way.

```sh
ledgerlint gen --n 500 --seed 1 --error-rate 0.08 --out data

# Findings view: a run
ledgerlint run --data data --store store.db --json > run.json

# Evaluation view: needs the run ID and the same data
A=$(python -c "import json; print(json.load(open('run.json'))['run_id'])")
ledgerlint eval --data data --run "$A" --store store.db --json > eval.json

# Diff view: a second run with an override, then diff A -> B
printf 'rules:\n  - id: TAX_MISCALC\n    severity: warn\n    params:\n      tolerance_fen: 2\n' > override.yaml
ledgerlint run --data data --override override.yaml --store store.db --json > run_b.json
B=$(python -c "import json; print(json.load(open('run_b.json'))['run_id'])")
ledgerlint diff "$A" "$B" --store store.db --json > diff.json
```

Each `--json` command prints one JSON object to stdout, so redirect it to a file. The viewer reads UTF-8 files (with or without a byte-order mark) and UTF-16 files with a byte-order mark, which is what Windows PowerShell 5.1's `>` writes.

## The views

### Findings

- Run metadata: file name, run ID, creation time, rule-pack version, tool version, both hashes, and finding counts by severity.
- Filters:
  - **Error code**: the codes present in the run.
  - **Severity**: always `error` and `warn`, plus any other severity in the data.
  - **Voucher ID contains**: a case-insensitive substring match.
  - **Clear filters** resets all three.

  The line above the table counts the matching findings and the total.
- A table of the findings in contract order, one page at a time. Choose 25, 50 (the default), 100, or 250 rows per page and move with **Previous** and **Next**. Only the current page is in the DOM, so runs with thousands of findings stay responsive.
- **Show evidence** opens a side panel. It shows the finding's identity and its `evidence` object as pretty-printed JSON. To close the panel, press **Esc** or **Close**. Focus returns to the button that opened it.

### Evaluation

- Metadata: run ID, clean (unlabelled) voucher count, and the number of error codes.
- A table with one row per error code (in the file's order, which is lexicographic) and an **Overall** row in the table footer. Columns are TP, FP, FN, precision, recall, F1, and FP rate, with ratios shown to three decimals.
- A `null` metric (zero denominator) is shown as italic **n/a**, not as 0.
- An inline SVG bar chart draws each metric on a 0–1 scale for each code and for the overall row:
  - Each bar is labelled with its value.
  - A real 0 is a short solid tick.
  - A `null` value has no bar. It is drawn as an empty dashed outline labelled “n/a — no value”, so it cannot be mistaken for 0.
- If `per_code` is empty, the table says so and still shows the overall row.

### Run diff

- Header: run A (before), run B (after), whether the input or the rule pack changed, and the changed rule IDs, followed by a one-line count summary.
- One paged table for each of the contract's four arrays, in the CLI's order:
  - **Added**: findings only in run B.
  - **Removed**: findings only in run A.
  - **Changed severity**: shows `before → after` severity badges.
  - **Changed details**: same severity. The **Changes** column lists each differing field, such as `evidence.tolerance_fen: 1 → 2`, together with any message change.
- **Compare**, on the changed rows, opens the side panel. It shows what changed and the full before and after findings, each with its evidence JSON.
- Empty arrays show “None.”, and an identical pair of runs says there are no differences.

## Safety and limitations

- All data is written to the page as text (`textContent` and text nodes). The code never assigns HTML strings. A message such as `<script>…</script> & <b>` appears literally; `viewer/sample/run_untrusted_text.json` demonstrates this.
- A Content-Security-Policy `<meta>` tag allows only the local `app.js` and `style.css` and sets `connect-src 'none'`, so the page cannot make network requests.
- The viewer shows the data as given. It does not recompute metrics or amounts. Evidence amounts are the CLI's integer fen.
- There is no sorting by column, no deep links, and no persistence between page loads.

## Samples (`viewer/sample/`)

All samples are synthetic. They were generated by the CLI except for the three hand-written files at the end of the table.

| File | Size | What it is |
| --- | ---: | --- |
| `run.json` | 10.4 KB | `run --json`: 500 vouchers, seed 1, error rate 0.08, default pack (35 findings) |
| `eval.json` | 0.6 KB | `eval --json` for `run.json` |
| `run_a.json` | 9.0 KB | run with `DATE_OUT_OF_PERIOD` disabled |
| `run_b.json` | 9.4 KB | run with `TAX_MISCALC tolerance_fen: 2`, `DUPLICATE_INVOICE severity: warn`, `ACCOUNT_DIRECTION` disabled |
| `eval_partial.json` | 0.7 KB | `eval --json` for `run_a.json` (E04 precision is `null`) |
| `diff.json` | 15.8 KB | `diff` A → B: 6 added, 3 removed, 12 changed severity, 8 changed details |
| `run_empty.json`, `eval_empty.json` | 0.3 / 0.2 KB | 200 clean vouchers (seed 2, error rate 0): no findings, empty `per_code`, null overall ratios |
| `diff_empty.json` | 0.2 KB | `run.json` diffed with itself |
| `run_large.json` | 1.51 MB | 21,000 vouchers, seed 7, error rate 0.25: 5,288 findings |
| `run_untrusted_text.json` | 1.0 KB | hand-written run with `<script>`, `<img onerror>`, `&`, and `&amp;` in IDs, messages, and evidence |
| `broken.json` | 0.1 KB | hand-written truncated JSON, which should show an error |
| `not_ledgerlint.json` | 0.1 KB | hand-written valid JSON that matches no kind, which should show an error |

To regenerate the samples (run IDs and timestamps will differ):

```sh
ledgerlint gen --n 500 --seed 1 --error-rate 0.08 --out data
printf 'rules:\n  - id: DATE_OUT_OF_PERIOD\n    enabled: false\n' > ov_a.yaml
printf 'rules:\n  - id: TAX_MISCALC\n    params:\n      tolerance_fen: 2\n  - id: DUPLICATE_INVOICE\n    severity: warn\n  - id: ACCOUNT_DIRECTION\n    enabled: false\n' > ov_b.yaml
rid() { python -c "import json,sys; print(json.load(open(sys.argv[1]))['run_id'])" "$1"; }
ledgerlint run --data data --store s.db --json > run.json
ledgerlint eval --data data --run "$(rid run.json)" --store s.db --json > eval.json
ledgerlint run --data data --override ov_a.yaml --store s.db --json > run_a.json
ledgerlint run --data data --override ov_b.yaml --store s.db --json > run_b.json
ledgerlint eval --data data --run "$(rid run_a.json)" --store s.db --json > eval_partial.json
ledgerlint diff "$(rid run_a.json)" "$(rid run_b.json)" --store s.db --json > diff.json
ledgerlint gen --n 200 --seed 2 --error-rate 0 --out clean
ledgerlint run --data clean --store s.db --json > run_empty.json
ledgerlint eval --data clean --run "$(rid run_empty.json)" --store s.db --json > eval_empty.json
ledgerlint diff "$(rid run.json)" "$(rid run.json)" --store s.db --json > diff_empty.json
ledgerlint gen --n 21000 --seed 7 --error-rate 0.25 --out big
ledgerlint run --data big --store big.db --json > run_large.json
```

For a larger stress file, raise `--n`. For example, `--n 25000 --error-rate 0.25` gives about 6,200 findings in about 1.8 MB.

## Tests

The viewer has no build step and no JavaScript dependencies; the tests need only Node.js (version 20 or later), with nothing to install.

- `node --test tests/viewer_app.test.js tests/viewer_dom.test.js`, run from the repository root, runs both JS suites:
  - `viewer_app.test.js` unit-tests detection (including documents that match two kinds), validation of the top-level fields and of each finding and metric, error messages, filtering, pagination, n/a formatting and bars, before/after change extraction, and values such as `constructor` or `__proto__`.
  - `viewer_dom.test.js` loads the real `index.html` into a small in-process DOM (`tests/viewer_dom_shim.js`), starts the viewer, and loads the samples through the file input and by drop. It checks every view, the filters, paging, the evaluation table and chart (including n/a), the four diff sections, the evidence panel (open, Close, Esc, focus), on-page errors, and that untrusted text appears literally. The shim refuses `innerHTML` and similar APIs, so any use of them fails the tests.
- `python -m pytest tests/test_viewer.py` checks the page structure, the banner, labelled controls, and semantic tables. It also checks that `app.js` has no network or HTML-parsing calls, that the samples have the contract's keys, and that the large sample has at least 5,000 findings and is under 2 MB. Its last test runs both JS suites with Node. Locally that test is skipped if `node` is not on PATH; when `GITHUB_ACTIONS` is set (as in CI) it fails instead.
