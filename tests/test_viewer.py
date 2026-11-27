"""Static checks for the local report viewer (viewer/) and its sample files.

These tests need only Python. If Node.js is on PATH, the JS unit tests in
tests/viewer_app.test.js are also run; otherwise that one test is skipped.
"""

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_VIEWER = _ROOT / "viewer"
_SAMPLE = _VIEWER / "sample"

_KIND_KEYS: dict[str, list[str]] = {
    "run": [
        "run_id",
        "created_at",
        "input_hash",
        "rulepack_hash",
        "rulepack_version",
        "tool_version",
        "findings",
    ],
    "eval": ["run_id", "clean_vouchers", "per_code", "overall"],
    "diff": [
        "run_a",
        "run_b",
        "input_changed",
        "rulepack_changed",
        "changed_rule_ids",
        "added",
        "removed",
        "changed_severity",
        "changed_details",
    ],
}
_FINDING_KEYS = [
    "voucher_id",
    "rule_id",
    "error_code",
    "severity",
    "message",
    "evidence",
]
_METRIC_KEYS = ["tp", "fp", "fn", "precision", "recall", "f1", "false_positive_rate"]
_CLI_SAMPLES = {
    "run.json": "run",
    "run_a.json": "run",
    "run_b.json": "run",
    "run_empty.json": "run",
    "run_large.json": "run",
    "eval.json": "eval",
    "eval_partial.json": "eval",
    "eval_empty.json": "eval",
    "diff.json": "diff",
    "diff_empty.json": "diff",
}
_SVG_NS = "http://www.w3.org/2000/svg"


class _Collector(HTMLParser):
    """Collect start tags (with attributes) and visible text from HTML."""

    def __init__(self) -> None:
        """Start with empty element and text lists."""
        super().__init__()
        self.elements: list[tuple[str, dict[str, str]]] = []
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record a start tag and its attributes."""
        self.elements.append((tag, {k: v or "" for k, v in attrs}))

    def handle_data(self, data: str) -> None:
        """Record text content."""
        self.text.append(data)


def _parse_html() -> _Collector:
    collector = _Collector()
    collector.feed((_VIEWER / "index.html").read_text(encoding="utf-8"))
    return collector


def _by_id(page: _Collector) -> dict[str, tuple[str, dict[str, str]]]:
    return {attrs["id"]: (tag, attrs) for tag, attrs in page.elements if "id" in attrs}


def _load(name: str) -> Any:
    return json.loads((_SAMPLE / name).read_text(encoding="utf-8"))


def _kind(doc: Any) -> str | None:
    if not isinstance(doc, dict):
        return None
    matches = [k for k, keys in _KIND_KEYS.items() if all(key in doc for key in keys)]
    return matches[0] if len(matches) == 1 else None


def test_page_has_banner_and_local_assets_only() -> None:
    """The advisory banner is visible and all assets are local files."""
    page = _parse_html()
    ids = _by_id(page)
    text = " ".join(" ".join(page.text).split())
    assert "Advisory only — this viewer does not modify books" in text
    assert ids["advisory-banner"][0] == "p"
    scripts = [a for t, a in page.elements if t == "script"]
    assert scripts == [{"src": "app.js"}]
    links = [a for t, a in page.elements if t == "link"]
    assert links == [{"rel": "stylesheet", "href": "style.css"}]
    csp = [a for t, a in page.elements if t == "meta" and a.get("http-equiv")]
    assert len(csp) == 1 and "connect-src 'none'" in csp[0]["content"]


def test_page_has_loader_views_and_controls() -> None:
    """File picker, drop zone, error region, views, filters and panels exist."""
    page = _parse_html()
    ids = _by_id(page)
    tag, attrs = ids["file-input"]
    assert tag == "input" and attrs["type"] == "file" and "multiple" in attrs
    assert ids["drop-zone"][0] == "div"
    assert ids["messages"][1].get("role") == "alert"
    for view in ("findings", "eval", "diff"):
        assert ids[f"tab-{view}"][0] == "button"
        assert ids[f"tab-{view}"][1]["type"] == "button"
        assert ids[f"view-{view}"][0] == "section"
    assert ids["filter-code"][0] == "select"
    assert ids["filter-severity"][0] == "select"
    assert ids["filter-voucher"][1]["type"] == "search"
    labelled = {a["for"] for t, a in page.elements if t == "label" and "for" in a}
    assert {
        "file-input",
        "filter-code",
        "filter-severity",
        "filter-voucher",
    } <= labelled
    for key in ("added", "removed", "changed_severity", "changed_details"):
        assert f"diff-{key}" in ids
    assert ids["evidence-panel"][0] == "aside"
    assert ids["evidence-close"][0] == "button"


def test_eval_table_is_semantic() -> None:
    """The evaluation table has a caption, column headers and the four metrics."""
    page = _parse_html()
    tags = [t for t, _ in page.elements]
    assert {"table", "caption", "thead", "tbody", "tfoot"} <= set(tags)
    headers = [a.get("scope") for t, a in page.elements if t == "th"]
    assert headers.count("col") == 8
    text = " ".join(page.text)
    for label in ("Precision", "Recall", "F1", "FP rate"):
        assert label in text


def test_script_uses_no_network_and_no_html_sinks() -> None:
    """app.js never parses data as HTML and makes no network requests."""
    js = (_VIEWER / "app.js").read_text(encoding="utf-8")
    for banned in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "createContextualFragment",
        "DOMParser",
        "eval(",
        "new Function",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "EventSource",
        "sendBeacon",
        "import(",
        "localStorage",
    ):
        assert banned not in js, banned
    for name in ("app.js", "style.css", "index.html"):
        content = (_VIEWER / name).read_text(encoding="utf-8").replace(_SVG_NS, "")
        assert not re.search(r"https?://|//cdn|@import", content), name
    assert "textContent" in js and "createTextNode" in js


def test_cli_samples_match_contract() -> None:
    """Each CLI-generated sample has exactly the contract's keys, in order."""
    for name, kind in _CLI_SAMPLES.items():
        doc = _load(name)
        assert _kind(doc) == kind, name
        assert list(doc) == _KIND_KEYS[kind], name
        findings: list[Any] = []
        if kind == "run":
            findings = doc["findings"]
        elif kind == "diff":
            findings = doc["added"] + doc["removed"]
            for pair in doc["changed_severity"] + doc["changed_details"]:
                assert list(pair) == ["before", "after"]
                findings += [pair["before"], pair["after"]]
        else:
            for metrics in [*doc["per_code"].values(), doc["overall"]]:
                assert list(metrics) == _METRIC_KEYS
        for finding in findings:
            assert list(finding) == _FINDING_KEYS, name
            assert isinstance(finding["evidence"], dict)


def test_samples_cover_views_and_edge_cases() -> None:
    """Samples are mutually consistent and cover nulls, empties and all diff arrays."""
    run, run_a, run_b = _load("run.json"), _load("run_a.json"), _load("run_b.json")
    assert _load("eval.json")["run_id"] == run["run_id"]
    assert _load("eval_partial.json")["run_id"] == run_a["run_id"]
    diff = _load("diff.json")
    assert (diff["run_a"], diff["run_b"]) == (run_a["run_id"], run_b["run_id"])
    for key in ("added", "removed", "changed_severity", "changed_details"):
        assert diff[key], key
        assert _load("diff_empty.json")[key] == []
    partial = _load("eval_partial.json")["per_code"]
    assert any(v is None for m in partial.values() for v in m.values())
    assert _load("eval_empty.json")["per_code"] == {}
    assert _load("run_empty.json")["findings"] == []


def test_large_sample_size() -> None:
    """The large sample has at least 5,000 findings and stays under 2 MB."""
    path = _SAMPLE / "run_large.json"
    assert len(_load("run_large.json")["findings"]) >= 5000
    assert path.stat().st_size < 2_000_000


def test_error_and_untrusted_samples() -> None:
    """Broken, wrong-shape and markup-bearing samples are present and as described."""
    with pytest.raises(json.JSONDecodeError):
        _load("broken.json")
    assert _kind(_load("not_ledgerlint.json")) is None
    doc = _load("run_untrusted_text.json")
    assert _kind(doc) == "run"
    raw = json.dumps(doc)
    assert "<script>" in raw and "&" in raw and "<img" in raw


def test_detect_kind_rejects_ambiguous_documents() -> None:
    """A document with two kinds' keys is rejected, both here and in app.js.

    Python cannot execute app.js, so without Node this checks that
    ``detectKind`` in app.js accepts only an exactly-one match; the behaviour
    itself is exercised by the Node suite (run by the next test when Node is
    on PATH).
    """
    run, ev = _load("run.json"), _load("eval.json")
    assert _kind({**run, **ev}) is None
    assert _kind({**run, **_load("diff.json")}) is None
    js = (_VIEWER / "app.js").read_text(encoding="utf-8")
    body = re.search(r"function detectKind\(doc\) \{(.*?)\n  \}\n", js, re.DOTALL)
    assert body is not None
    assert "return matches.length === 1 ? matches[0] : null;" in body.group(1)
    assert ">= 1" not in body.group(1) and "matches[0] :" in body.group(1)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_js_unit_tests_pass_under_node() -> None:
    """Run the Node unit tests for viewer/app.js when Node is available."""
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "--test", str(_ROOT / "tests" / "viewer_app.test.js")],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
