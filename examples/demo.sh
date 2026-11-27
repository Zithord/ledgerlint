#!/usr/bin/env bash
set -euo pipefail

if ! command -v ledgerlint >/dev/null 2>&1; then
    printf '%s\n' 'ledgerlint is not installed or not on PATH. Follow the README quickstart first.' >&2
    exit 1
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/ledgerlint-demo.XXXXXXXX")
printf 'Demo outputs (kept for inspection): %s\n' "$work"

ledgerlint gen --n 500 --seed 1 --error-rate 0.08 --out "$work/data"
run_json=$(ledgerlint run --data "$work/data" --store "$work/runs.duckdb" --json)
run_id=$(printf '%s\n' "$run_json" | python -c 'import json, sys; print(json.load(sys.stdin)["run_id"])')
printf 'Run ID: %s\n' "$run_id"
ledgerlint eval --data "$work/data" --store "$work/runs.duckdb" --run "$run_id"
