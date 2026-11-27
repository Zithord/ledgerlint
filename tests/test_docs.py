"""Check generated documentation against the shipped pack and CLI output."""

import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from ledgerlint.cli import app

_ROOT = Path(__file__).resolve().parents[1]
_RULES = _ROOT / "docs/rules.md"
_PACK = _ROOT / "src/ledgerlint/rulepacks/default.yaml"


def _render_rule_defaults() -> str:
    pack = yaml.safe_load(_PACK.read_text(encoding="utf-8"))
    rows = [
        f"Pack version: `{pack['version']}`.",
        "",
        "| Rule ID | Error code | Enabled | Severity | Parameters |",
        "| --- | --- | --- | --- | --- |",
    ]
    for rule in pack["rules"]:
        enabled = json.dumps(rule["enabled"])
        params = json.dumps(rule["params"], sort_keys=True).replace("|", r"\|")
        rows.append(
            f"| `{rule['id']}` | `{rule['error_code']}` | `{enabled}` | "
            f"`{rule['severity']}` | `{params}` |"
        )
    return "\n".join(rows) + "\n"


def _replace_section(text: str, name: str, body: str) -> str:
    start, end = f"<!-- BEGIN {name} -->\n", f"<!-- END {name} -->"
    before, section = text.split(start)
    _, after = section.split(end)
    return before + start + body + end + after


def _rules_generated(document: str) -> str:
    return _replace_section(document, "RULE DEFAULTS", _render_rule_defaults())


def test_rule_defaults_match_yaml() -> None:
    """Require every default rule and its configuration to match the reference."""
    document = _RULES.read_text(encoding="utf-8")
    assert document == _rules_generated(document)


def test_readme_matches_demo_evaluation(tmp_path: Path) -> None:
    """Run the documented demo fixture and compare the exact evaluation table."""
    runner = CliRunner()
    data = str(tmp_path / "data")
    store = str(tmp_path / "runs.duckdb")

    def invoke(args: list[str]) -> str:
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        return result.stdout

    invoke(["gen", "--n", "500", "--seed", "1", "--error-rate", "0.08", "--out", data])
    run_json = invoke(["run", "--data", data, "--store", store, "--json"])
    run_id = json.loads(run_json)["run_id"]
    table = invoke(["eval", "--data", data, "--store", store, "--run", run_id])
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    assert readme == _replace_section(readme, "DEMO EVALUATION", table)


if __name__ == "__main__":
    _RULES.write_text(
        _rules_generated(_RULES.read_text(encoding="utf-8")), encoding="utf-8"
    )
