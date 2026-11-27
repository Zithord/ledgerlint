"""Smoke tests for the installed package and CLI."""

import re
from importlib.metadata import version

import pytest
from typer import rich_utils
from typer.testing import CliRunner

from ledgerlint.cli import app

runner = CliRunner()
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def _assert_help_text(output: str) -> None:
    text = _ANSI_ESCAPE.sub("", output)
    assert "Usage:" in text
    assert "--version" in text


def test_version() -> None:
    """The version flag prints the installed package version."""
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == version("ledgerlint")


def test_help_without_arguments() -> None:
    """The stub displays help when invoked without arguments."""
    result = runner.invoke(app, [])
    assert result.exit_code == 0, result.output
    _assert_help_text(result.output)


def test_help_without_arguments_with_ansi(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forced Rich styling must not obscure the expected help text."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(rich_utils, "FORCE_TERMINAL", True)
    # Select ANSI colors even on Windows consoles without virtual terminal support.
    monkeypatch.setattr(rich_utils, "COLOR_SYSTEM", "standard")

    result = runner.invoke(app, [])
    assert result.exit_code == 0, result.output
    assert _ANSI_ESCAPE.search(result.output), repr(result.output)
    _assert_help_text(result.output)
