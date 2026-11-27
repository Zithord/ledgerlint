$ErrorActionPreference = 'Stop'

$cli = Get-Command ledgerlint -CommandType Application -ErrorAction SilentlyContinue
if (-not $cli) {
    throw 'ledgerlint is not installed or not on PATH. Follow the README quickstart first.'
}

$work = Join-Path ([System.IO.Path]::GetTempPath()) ('ledgerlint-demo-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null
Write-Output "Demo outputs (kept for inspection): $work"

$data = Join-Path $work 'data'
$store = Join-Path $work 'runs.duckdb'
& $cli.Source gen --n 500 --seed 1 --error-rate 0.08 --out $data
if ($LASTEXITCODE -ne 0) { throw "ledgerlint gen failed (exit $LASTEXITCODE)." }

$runJson = & $cli.Source run --data $data --store $store --json
if ($LASTEXITCODE -ne 0) { throw "ledgerlint run failed (exit $LASTEXITCODE)." }
$runId = ($runJson | ConvertFrom-Json).run_id
Write-Output "Run ID: $runId"

& $cli.Source eval --data $data --store $store --run $runId
if ($LASTEXITCODE -ne 0) { throw "ledgerlint eval failed (exit $LASTEXITCODE)." }
