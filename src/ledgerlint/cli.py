"""Command-line entry point for ledgerlint."""

import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import duckdb
import typer
from pydantic import ValidationError

from ledgerlint import __version__
from ledgerlint.evaluation import evaluate, render_markdown
from ledgerlint.generator import generate, read_dataset, write_dataset
from ledgerlint.models import Finding
from ledgerlint.rules.engine import load_rule_pack, run_rules
from ledgerlint.store import RunDiff, SnapshotStore, hash_vouchers

app = typer.Typer(add_completion=False)
_DEFAULT_STORE = Path("runs.duckdb")
_StoreOption = Annotated[
    Path, typer.Option(help="Path to the local snapshot database.")
]
_JsonOption = Annotated[bool, typer.Option("--json", help="Print one JSON document.")]


@app.callback(invoke_without_command=True)
def main(
    context: typer.Context,
    version: Annotated[
        bool, typer.Option("--version", help="Show the version and exit.")
    ] = False,
) -> None:
    """Generate synthetic vouchers and review advisory findings."""
    if version:
        typer.echo(__version__)
        raise typer.Exit()
    if context.invoked_subcommand is None:
        typer.echo(context.get_help())


def _fail(message: str) -> None:
    typer.echo("Error: " + " ".join(message.splitlines()), err=True)
    raise typer.Exit(code=1)


@contextmanager
def _cli_errors(operation: str) -> Iterator[None]:
    try:
        yield
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_url=False)[0]
        location = ".".join(map(str, error["loc"]))
        detail = f"{location}: {error['msg']}" if location else error["msg"]
        _fail(f"{operation}: {detail}")
    except KeyError as exc:
        _fail(f"{operation}: {exc.args[0]}")
    except (OSError, ValueError, duckdb.Error) as exc:
        _fail(f"{operation}: {exc}")


def _print_json(value: object) -> None:
    typer.echo(json.dumps(value, separators=(",", ":"), allow_nan=False))


@app.command()
def gen(
    n: Annotated[int, typer.Option(help="Number of vouchers to generate.")],
    seed: Annotated[int, typer.Option(help="Seed for reproducible generation.")],
    out: Annotated[Path, typer.Option(help="Directory for the generated dataset.")],
    error_rate: Annotated[
        float, typer.Option(help="Error injection rate from 0 to 1.")
    ] = 0.0,
) -> None:
    """Generate a synthetic dataset with ground-truth labels."""
    with _cli_errors("Could not generate dataset"):
        dataset = generate(n, seed, error_rate=error_rate)
        write_dataset(dataset, out)
        typer.echo(
            f"Wrote {len(dataset.vouchers)} vouchers and {len(dataset.labels)} labels to {out}."
        )


@app.command()
def run(
    data: Annotated[Path, typer.Option(help="Directory containing the dataset.")],
    override: Annotated[Path | None, typer.Option(help="YAML rule overrides.")] = None,
    store: _StoreOption = _DEFAULT_STORE,
    json_output: _JsonOption = False,
) -> None:
    """Check a dataset and save the findings as a new run."""
    with _cli_errors("Could not run checks"):
        dataset = read_dataset(data)
        pack, _ = load_rule_pack(override_path=override)
        findings = run_rules(dataset.vouchers, pack)
        snapshot = SnapshotStore(store).append_run(dataset.vouchers, pack, findings)
        if json_output:
            _print_json(
                {
                    "run_id": snapshot.run_id,
                    "created_at": snapshot.created_at.isoformat(),
                    "input_hash": snapshot.input_hash,
                    "rulepack_hash": snapshot.rulepack_hash,
                    "rulepack_version": snapshot.rulepack_version,
                    "tool_version": snapshot.tool_version,
                    "findings": [
                        finding.model_dump(mode="json") for finding in findings
                    ],
                }
            )
        else:
            severity = Counter(finding.severity for finding in findings)
            typer.echo(f"Run ID: {snapshot.run_id}")
            typer.echo(
                f"Findings: {len(findings)} ({severity['error']} errors, "
                f"{severity['warn']} warnings)"
            )
            for code, count in sorted(
                Counter(finding.error_code for finding in findings).items()
            ):
                typer.echo(f"  {code}: {count}")


@app.command("eval")
def evaluate_run(
    data: Annotated[
        Path, typer.Option(help="Directory containing the dataset and labels.")
    ],
    run_id: Annotated[
        str, typer.Option("--run", help="ID of the stored run to evaluate.")
    ],
    store: _StoreOption = _DEFAULT_STORE,
    json_output: _JsonOption = False,
) -> None:
    """Evaluate a stored run against the matching dataset's labels."""
    with _cli_errors("Could not evaluate run"):
        dataset = read_dataset(data)
        snapshots = SnapshotStore(store)
        snapshot = snapshots.get_run(run_id)
        if snapshot.input_hash != hash_vouchers(dataset.vouchers):
            _fail(
                f"Input hash mismatch: vouchers in {data} do not match run {run_id!r}."
            )
        result = evaluate(
            dataset.vouchers, dataset.labels, snapshots.get_findings(run_id)
        )
        if json_output:
            _print_json({"run_id": run_id, **result})
        else:
            typer.echo(render_markdown(result), nl=False)


def _finding_key(finding: Finding) -> str:
    return f"{finding.voucher_id} {finding.rule_id} {finding.error_code}"


def _finding_details(finding: Finding) -> str:
    return f"{finding.message} {json.dumps(finding.evidence, sort_keys=True)}"


def _print_diff(run_a: str, run_b: str, changes: RunDiff) -> None:
    typer.echo(f"Run diff: {run_a} -> {run_b}")
    typer.echo(f"Input changed: {'yes' if changes.input_changed else 'no'}")
    typer.echo(f"Rule pack changed: {'yes' if changes.rulepack_changed else 'no'}")
    typer.echo(f"Changed rule IDs: {', '.join(changes.changed_rule_ids) or 'none'}")
    for title, findings in (("Added", changes.added), ("Removed", changes.removed)):
        typer.echo(f"{title} ({len(findings)}):")
        for finding in findings:
            typer.echo(
                f"  {_finding_key(finding)} [{finding.severity}] {finding.message}"
            )
    typer.echo(f"Changed severity ({len(changes.changed_severity)}):")
    for change in changes.changed_severity:
        typer.echo(
            f"  {_finding_key(change.before)} [{change.before.severity} -> {change.after.severity}]"
        )
    typer.echo(f"Changed details ({len(changes.changed_details)}):")
    for detail in changes.changed_details:
        typer.echo(
            f"  {_finding_key(detail.before)} [{detail.before.severity}] "
            f"{_finding_details(detail.before)} -> {_finding_details(detail.after)}"
        )


@app.command()
def diff(
    run_a: Annotated[str, typer.Argument(help="Before run ID.")],
    run_b: Annotated[str, typer.Argument(help="After run ID.")],
    store: _StoreOption = _DEFAULT_STORE,
    json_output: _JsonOption = False,
) -> None:
    """Compare the findings of two stored runs, from A to B."""
    with _cli_errors("Could not compare runs"):
        changes = SnapshotStore(store).diff(run_a, run_b)
        if json_output:
            _print_json(
                {
                    "run_a": run_a,
                    "run_b": run_b,
                    "input_changed": changes.input_changed,
                    "rulepack_changed": changes.rulepack_changed,
                    "changed_rule_ids": list(changes.changed_rule_ids),
                    "added": [
                        finding.model_dump(mode="json") for finding in changes.added
                    ],
                    "removed": [
                        finding.model_dump(mode="json") for finding in changes.removed
                    ],
                    "changed_severity": [
                        {
                            "before": change.before.model_dump(mode="json"),
                            "after": change.after.model_dump(mode="json"),
                        }
                        for change in changes.changed_severity
                    ],
                    "changed_details": [
                        {
                            "before": detail.before.model_dump(mode="json"),
                            "after": detail.after.model_dump(mode="json"),
                        }
                        for detail in changes.changed_details
                    ],
                }
            )
        else:
            _print_diff(run_a, run_b, changes)


@app.command()
def clear(
    store: _StoreOption,
    yes: Annotated[
        bool, typer.Option("--yes", help="Confirm deletion of all saved runs.")
    ] = False,
) -> None:
    """Remove all saved runs and findings from the specified store."""
    if not yes:
        _fail("Refusing to clear snapshots without --yes.")
    with _cli_errors("Could not clear snapshots"):
        SnapshotStore(store).clear()
        typer.echo(f"Cleared snapshots in {store}.")
