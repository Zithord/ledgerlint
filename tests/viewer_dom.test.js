// DOM-level tests for viewer/app.js: the real index.html is loaded into a
// small in-process DOM (tests/viewer_dom_shim.js), the viewer is started on
// it, and sample files are "chosen" through the file input.
// Run from the repository root with:  node --test tests/viewer_dom.test.js
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const V = require("../viewer/app.js");
const { Event, findAll, parseHtml } = require("./viewer_dom_shim.js");

const VIEWER = path.join(__dirname, "..", "viewer");
const SAMPLE = path.join(VIEWER, "sample");

/** Start the viewer on a fresh copy of index.html. */
function openViewer() {
  const doc = parseHtml(fs.readFileSync(path.join(VIEWER, "index.html"), "utf8"));
  V.startViewer(doc);
  const $ = (id) => {
    const el = doc.getElementById(id);
    assert.ok(el, "missing #" + id);
    return el;
  };
  return { doc, $ };
}

/** A File-like object for a sample (or for given text). */
function sampleFile(name, text) {
  const bytes = text === undefined ? fs.readFileSync(path.join(SAMPLE, name)) : Buffer.from(text, "utf8");
  return {
    name,
    arrayBuffer: () => Promise.resolve(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length)),
  };
}

/** Choose files in the file input and wait until the viewer has rendered. */
async function choose(view, files) {
  const input = view.$("file-input");
  input.files = files;
  input.dispatchEvent(new Event("change", { bubbles: true }));
  await new Promise((resolve) => setImmediate(resolve));
}

const text = (el) => el.textContent.replace(/\s+/g, " ").trim();
const byTag = (root, tag) => findAll(root, (n) => n.tagName === tag);
const visible = (view, id) => {
  for (let n = view.$(id); n && n.tagName; n = n.parentNode) {
    if (n.hidden) {
      return false;
    }
  }
  return true;
};

function setValue(view, id, value, eventType) {
  const el = view.$(id);
  el.value = value;
  el.dispatchEvent(new Event(eventType, { bubbles: true }));
}

/** Body rows of the paged table rendered inside `hostId`. */
function tableRows(view, hostId) {
  const tbody = byTag(view.$(hostId), "tbody")[0];
  return tbody ? tbody.children : [];
}

function pagerButton(view, hostId, label) {
  return byTag(view.$(hostId), "button").find((b) => text(b).includes(label));
}

function definitionList(dl) {
  const out = {};
  const items = dl.children;
  for (let i = 0; i + 1 < items.length; i += 2) {
    out[text(items[i])] = text(items[i + 1]);
  }
  return out;
}

test("before anything is loaded, each view shows its empty message", () => {
  const view = openViewer();
  assert.ok(visible(view, "findings-empty"));
  assert.ok(!visible(view, "findings-content"));
  assert.ok(view.$("view-eval").hidden && view.$("view-diff").hidden);
  assert.equal(view.$("tab-findings").getAttribute("aria-pressed"), "true");
  assert.ok(view.$("evidence-panel").hidden);
});

test("loading a run shows metadata, counts and the first page of findings", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("run.json")]);
  const run = JSON.parse(fs.readFileSync(path.join(SAMPLE, "run.json"), "utf8"));
  assert.equal(text(view.$("messages")), "");
  assert.match(text(view.$("loaded-list")), /^run\.json — detected run \(findings\) document \(35 findings\)$/);
  assert.ok(visible(view, "findings-content"));
  assert.ok(!visible(view, "findings-empty"));
  const meta = definitionList(view.$("run-meta"));
  assert.equal(meta["Run ID"], run.run_id);
  assert.equal(meta["Input hash"], run.input_hash);
  assert.equal(meta["Rule pack version"], "1");
  assert.equal(meta.Findings, "35 (error: 35)");
  assert.equal(text(view.$("findings-count")), "35 of 35 findings shown.");
  const rows = tableRows(view, "findings-table");
  assert.equal(rows.length, 35);
  assert.deepEqual(rows[0].children.slice(0, 5).map(text), ["1", run.findings[0].voucher_id, run.findings[0].rule_id, "E01", "error"]);
  const codes = view.$("filter-code").options.map((o) => o.value);
  assert.deepEqual(codes, ["", "E01", "E02", "E03", "E04", "E05"]);
  assert.deepEqual(view.$("filter-severity").options.map((o) => o.value), ["", "error", "warn"]);
});

test("findings filters by code, severity and voucher search, and Clear filters resets", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("run_b.json")]);
  const run = JSON.parse(fs.readFileSync(path.join(SAMPLE, "run_b.json"), "utf8"));
  const total = run.findings.length;
  const voucherCells = () => tableRows(view, "findings-table").map((r) => text(r.children[1]));

  setValue(view, "filter-code", "E03", "change");
  const e03 = run.findings.filter((f) => f.error_code === "E03");
  assert.equal(text(view.$("findings-count")), `${e03.length} of ${total} findings shown (filtered).`);
  assert.deepEqual(voucherCells(), e03.map((f) => f.voucher_id));

  setValue(view, "filter-code", "", "change");
  setValue(view, "filter-severity", "warn", "change");
  const warn = run.findings.filter((f) => f.severity === "warn");
  assert.ok(warn.length > 0);
  assert.deepEqual(voucherCells(), warn.map((f) => f.voucher_id));
  assert.ok(tableRows(view, "findings-table").every((r) => text(r.children[4]) === "warn"));

  setValue(view, "filter-severity", "", "change");
  const target = run.findings[3].voucher_id;
  setValue(view, "filter-voucher", target.slice(-4).toLowerCase(), "input");
  assert.ok(voucherCells().includes(target));
  assert.ok(voucherCells().every((v) => v.toLowerCase().includes(target.slice(-4).toLowerCase())));

  setValue(view, "filter-voucher", "no-such-voucher", "input");
  assert.equal(text(view.$("findings-count")), `0 of ${total} findings shown (filtered).`);
  assert.equal(text(view.$("findings-table")), "No findings match the current filters.");

  view.$("filter-code").value = "E01";
  view.$("filter-reset").click();
  assert.equal(view.$("filter-voucher").value, "");
  assert.equal(view.$("filter-code").value, "");
  assert.equal(text(view.$("findings-count")), `${total} of ${total} findings shown.`);
});

test("large runs are paged: page size, Previous/Next and the status line", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("run_large.json")]);
  const run = JSON.parse(fs.readFileSync(path.join(SAMPLE, "run_large.json"), "utf8"));
  const status = () => text(byTag(view.$("findings-table"), "span").find((s) => s.getAttribute("class") === "pager-status"));
  assert.equal(tableRows(view, "findings-table").length, 50);
  assert.equal(status(), "Rows 1–50 of 5288 · page 1 of 106");
  assert.ok(pagerButton(view, "findings-table", "Previous").disabled);
  assert.ok(!pagerButton(view, "findings-table", "Next").disabled);

  pagerButton(view, "findings-table", "Next").click();
  assert.equal(status(), "Rows 51–100 of 5288 · page 2 of 106");
  const first = tableRows(view, "findings-table")[0];
  assert.equal(text(first.children[0]), "51");
  assert.equal(text(first.children[1]), run.findings[50].voucher_id);
  assert.ok(!pagerButton(view, "findings-table", "Previous").disabled);

  pagerButton(view, "findings-table", "Previous").click();
  assert.equal(status(), "Rows 1–50 of 5288 · page 1 of 106");

  setValue(view, "page-size-findings", "250", "change");
  assert.equal(tableRows(view, "findings-table").length, 250);
  assert.equal(status(), "Rows 1–250 of 5288 · page 1 of 22");
  for (let i = 1; i < 22; i++) {
    pagerButton(view, "findings-table", "Next").click();
  }
  assert.equal(status(), "Rows 5251–5288 of 5288 · page 22 of 22");
  assert.equal(tableRows(view, "findings-table").length, 38);
  assert.ok(pagerButton(view, "findings-table", "Next").disabled);

  // A filter change returns to page 1.
  setValue(view, "filter-code", "E03", "change");
  assert.match(status(), /^Rows 1–\d+ of \d+ · page 1 of \d+$/);
});

test("an empty run says it has no findings", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("run_empty.json")]);
  assert.equal(text(view.$("findings-count")), "This run has no findings.");
  assert.equal(text(view.$("findings-table")), "No findings to show.");
  assert.equal(definitionList(view.$("run-meta")).Findings, "0");
});

test("loading an evaluation shows the table and bars, with null shown as n/a", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("eval_partial.json")]);
  assert.ok(!view.$("view-eval").hidden && view.$("view-findings").hidden);
  assert.equal(view.$("tab-eval").getAttribute("aria-pressed"), "true");
  assert.match(text(view.$("loaded-list")), /detected evaluation document \(5 error codes\)/);
  assert.equal(definitionList(view.$("eval-meta"))["Clean (unlabelled) vouchers"], "465");

  const rows = view.$("eval-tbody").children;
  assert.deepEqual(rows.map((r) => text(r.children[0])), ["E01", "E02", "E03", "E04", "E05"]);
  const e04 = rows[3].children.map(text);
  assert.deepEqual(e04, ["E04", "0", "0", "6", "n/a", "0.000", "0.000", "0.000"]);
  assert.equal(rows[3].children[4].getAttribute("class"), "num na");
  assert.equal(rows[3].children[5].getAttribute("class"), "num");
  const overall = view.$("eval-tfoot").children[0];
  assert.equal(overall.getAttribute("class"), "overall");
  assert.deepEqual(overall.children.map(text), ["Overall", "29", "0", "6", "1.000", "0.829", "0.906", "0.000"]);

  const svg = byTag(view.$("eval-chart"), "svg")[0];
  assert.equal(svg.namespaceURI, "http://www.w3.org/2000/svg");
  const rects = byTag(svg, "rect");
  assert.equal(rects.length, 6 * 4); // five codes plus overall, four metrics each
  const naBars = rects.filter((r) => r.getAttribute("class") === "bar-na");
  assert.equal(naBars.length, 1);
  assert.equal(byTag(svg, "text").filter((t) => text(t) === "n/a — no value").length, 1);
  const naValues = byTag(svg, "text").filter((t) => t.getAttribute("class") === "value na");
  assert.deepEqual(naValues.map(text), ["n/a"]);
  // A real zero is a zero-width bar plus a tick, not an n/a outline.
  const zeroTicks = byTag(svg, "line").filter((l) => l.getAttribute("class") === "zero-tick");
  assert.ok(zeroTicks.length > 0);
  const e04Recall = rects[3 * 4 + 1];
  assert.equal(e04Recall.getAttribute("class"), "bar bar-recall");
  assert.equal(e04Recall.getAttribute("width"), "0");
  const fullBar = rects[0];
  assert.equal(fullBar.getAttribute("width"), "360");
});

test("an empty evaluation still shows the overall row and n/a bars", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("eval_empty.json")]);
  assert.equal(text(view.$("eval-tbody")), "No error codes appear in the labels or the findings.");
  assert.equal(text(view.$("eval-tfoot").children[0].children[0]), "Overall");
  const rects = byTag(view.$("eval-chart"), "rect");
  assert.deepEqual(rects.map((r) => r.getAttribute("class")), ["bar-na", "bar-na", "bar-na", "bar bar-fpr"]);
});

test("loading a diff shows the header and all four sections", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("diff.json")]);
  const diff = JSON.parse(fs.readFileSync(path.join(SAMPLE, "diff.json"), "utf8"));
  assert.ok(!view.$("view-diff").hidden);
  const meta = definitionList(view.$("diff-meta"));
  assert.equal(meta["Run A (before)"], diff.run_a);
  assert.equal(meta["Run B (after)"], diff.run_b);
  assert.equal(meta["Input changed"], "no");
  assert.equal(meta["Rule pack changed"], "yes");
  assert.equal(meta["Changed rule IDs"], diff.changed_rule_ids.join(", "));
  assert.equal(text(view.$("diff-summary")), "6 added, 3 removed, 12 with changed severity, 8 with changed details.");
  const expected = { added: 6, removed: 3, changed_severity: 12, changed_details: 8 };
  for (const [key, count] of Object.entries(expected)) {
    assert.equal(text(view.$(`diff-${key}-count`)), `(${count})`, key);
    assert.equal(tableRows(view, `diff-${key}`).length, count, key);
  }
  assert.equal(text(tableRows(view, "diff-added")[0].children[1]), diff.added[0].voucher_id);
  assert.equal(text(tableRows(view, "diff-removed")[0].children[1]), diff.removed[0].voucher_id);
  const sevRow = tableRows(view, "diff-changed_severity")[0];
  const pair = diff.changed_severity[0];
  assert.equal(text(sevRow.children[4]), `${pair.before.severity} → ${pair.after.severity}`);
  const detailRow = tableRows(view, "diff-changed_details")[0];
  assert.match(text(detailRow.children[5]), /evidence\.tolerance_fen: 1 → 2/);
});

test("an empty diff says None. in each section", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("diff_empty.json")]);
  assert.equal(text(view.$("diff-summary")), "No finding differences between these runs.");
  for (const key of ["added", "removed", "changed_severity", "changed_details"]) {
    assert.equal(text(view.$(`diff-${key}`)), "None.", key);
    assert.equal(text(view.$(`diff-${key}-count`)), "(0)", key);
  }
});

test("several files at once: each is listed and the tabs switch views", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("run.json"), sampleFile("eval.json"), sampleFile("diff.json")]);
  assert.equal(view.$("loaded-list").children.length, 3);
  assert.ok(!view.$("view-diff").hidden, "the last file's view is shown");
  view.$("tab-findings").click();
  assert.ok(!view.$("view-findings").hidden && view.$("view-diff").hidden);
  assert.equal(view.$("tab-findings").getAttribute("aria-pressed"), "true");
  assert.equal(view.$("tab-diff").getAttribute("aria-pressed"), "false");
  assert.equal(tableRows(view, "findings-table").length, 35);
  view.$("tab-eval").click();
  assert.ok(!view.$("view-eval").hidden && view.$("view-findings").hidden);
  assert.equal(view.$("eval-tbody").children.length, 5);
});

test("bad files show a clear on-page error and keep loaded documents", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("run.json")]);
  const badRun = JSON.parse(fs.readFileSync(path.join(SAMPLE, "run.json"), "utf8"));
  badRun.run_id = 7;
  await choose(view, [
    sampleFile("broken.json"),
    sampleFile("not_ledgerlint.json"),
    sampleFile("bad_run.json", JSON.stringify(badRun)),
    { name: "unreadable.json", arrayBuffer: () => Promise.reject(new Error("permission denied")) },
  ]);
  const errors = view.$("messages").children;
  assert.equal(errors.length, 4);
  assert.ok(errors.every((p) => p.getAttribute("class") === "error"));
  assert.match(text(errors[0]), /^broken\.json: this is not valid JSON \(/);
  assert.match(text(errors[1]), /^not_ledgerlint\.json: valid JSON, but not a ledgerlint run, eval, or diff document/);
  assert.match(text(errors[2]), /^bad_run\.json: looks like a run \(findings\) document .*run_id is not a string/);
  assert.match(text(errors[3]), /^unreadable\.json: the file could not be read \(Error: permission denied\)\.$/);
  // The earlier run is still loaded and shown.
  assert.match(text(view.$("loaded-list")), /^run\.json — detected run/);
  assert.equal(tableRows(view, "findings-table").length, 35);
  // A later successful load clears old messages.
  await choose(view, [sampleFile("eval.json")]);
  assert.equal(view.$("messages").children.length, 0);
});

test("dropping files on the page loads them", async () => {
  const view = openViewer();
  const zone = view.$("drop-zone");
  view.doc.dispatchEvent(new Event("dragenter"));
  assert.ok(zone.classList.contains("dragging"));
  const drop = new Event("drop", { dataTransfer: { files: [sampleFile("eval.json")] } });
  view.doc.dispatchEvent(drop);
  assert.ok(drop.defaultPrevented);
  assert.ok(!zone.classList.contains("dragging"));
  await new Promise((resolve) => setImmediate(resolve));
  assert.ok(!view.$("view-eval").hidden);
});

test("Show evidence opens the panel; Close and Esc close it and restore focus", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("run.json")]);
  const run = JSON.parse(fs.readFileSync(path.join(SAMPLE, "run.json"), "utf8"));
  const panel = view.$("evidence-panel");
  const button = byTag(tableRows(view, "findings-table")[2], "button")[0];
  assert.equal(text(button), "Show evidence");
  assert.ok(panel.hidden);

  button.click();
  assert.equal(panel.hidden, false);
  assert.equal(view.doc.activeElement, view.$("evidence-title"));
  assert.equal(text(view.$("evidence-title")), `Evidence — run ${run.run_id}`);
  const meta = definitionList(byTag(view.$("evidence-body"), "dl")[0]);
  assert.equal(meta.Voucher, run.findings[2].voucher_id);
  assert.equal(meta["Error code"], run.findings[2].error_code);
  const pre = byTag(view.$("evidence-body"), "pre")[0];
  assert.deepEqual(JSON.parse(pre.textContent), run.findings[2].evidence);

  view.$("evidence-close").click();
  assert.equal(panel.hidden, true);
  assert.equal(view.$("evidence-body").childNodes.length, 0);
  assert.equal(view.doc.activeElement, button);

  button.click();
  assert.equal(panel.hidden, false);
  view.doc.dispatchEvent(new Event("keydown", { key: "Enter" }));
  assert.equal(panel.hidden, false, "other keys do not close the panel");
  view.doc.dispatchEvent(new Event("keydown", { key: "Escape" }));
  assert.equal(panel.hidden, true);

  // Switching views closes an open panel.
  button.click();
  view.$("tab-eval").click();
  assert.equal(panel.hidden, true);
});

test("Compare on a changed pair shows what changed and both findings", async () => {
  const view = openViewer();
  await choose(view, [sampleFile("diff.json")]);
  const diff = JSON.parse(fs.readFileSync(path.join(SAMPLE, "diff.json"), "utf8"));
  const button = byTag(tableRows(view, "diff-changed_details")[0], "button")[0];
  assert.equal(text(button), "Compare");
  button.click();
  assert.equal(view.$("evidence-panel").hidden, false);
  assert.equal(text(view.$("evidence-title")), "Evidence — detail change");
  const body = view.$("evidence-body");
  const changes = byTag(body, "ul")[0].children.map(text);
  assert.ok(changes.includes("evidence.tolerance_fen: 1 → 2"));
  const pres = byTag(body, "pre");
  assert.deepEqual(JSON.parse(pres[0].textContent), diff.changed_details[0].before.evidence);
  assert.deepEqual(JSON.parse(pres[1].textContent), diff.changed_details[0].after.evidence);
  const added = byTag(tableRows(view, "diff-added")[0], "button")[0];
  added.click();
  assert.equal(text(view.$("evidence-title")), "Evidence — added in run B");
});

test("untrusted text is rendered literally, never as markup", async () => {
  const view = openViewer();
  const before = findAll(view.doc, () => true).length;
  await choose(view, [sampleFile("run_untrusted_text.json")]);
  const run = JSON.parse(fs.readFileSync(path.join(SAMPLE, "run_untrusted_text.json"), "utf8"));
  const [first, second] = tableRows(view, "findings-table");
  assert.equal(text(first.children[1]), run.findings[0].voucher_id);
  assert.equal(first.children[5].textContent, run.findings[0].message);
  assert.equal(second.children[5].textContent, run.findings[1].message);
  byTag(first, "button")[0].click();
  const pre = byTag(view.$("evidence-body"), "pre")[0];
  assert.match(pre.textContent, /<img src=x onerror=alert\(1\)>/);
  assert.match(pre.textContent, /<a href=\\"javascript:alert\(1\)\\">link<\/a>/);
  // No element was created from the data: only the viewer's own tags exist.
  const tags = new Set(findAll(view.doc, () => true).map((n) => n.tagName));
  for (const bad of ["img", "b", "a"]) {
    assert.ok(!tags.has(bad), bad);
  }
  assert.equal(byTag(view.doc, "h1").length, 1); // the page's own heading
  assert.equal(byTag(view.doc, "script").length, 1); // the page's own app.js tag
  assert.ok(findAll(view.doc, () => true).length > before);
});

test("prototype-named values render as text with correct counts", async () => {
  const view = openViewer();
  const run = JSON.parse(fs.readFileSync(path.join(SAMPLE, "run_untrusted_text.json"), "utf8"));
  run.findings[0].severity = "constructor";
  run.findings[1].severity = "__proto__";
  run.findings[1].error_code = "toString";
  await choose(view, [sampleFile("proto.json", JSON.stringify(run))]);
  assert.equal(definitionList(view.$("run-meta")).Findings, "2 (__proto__: 1, constructor: 1)");
  assert.deepEqual(view.$("filter-code").options.map((o) => o.value), ["", "E01", "toString"]);
  assert.deepEqual(view.$("filter-severity").options.map((o) => o.value), ["", "error", "warn", "__proto__", "constructor"]);
  setValue(view, "filter-severity", "__proto__", "change");
  assert.equal(text(view.$("findings-count")), "1 of 2 findings shown (filtered).");
});
