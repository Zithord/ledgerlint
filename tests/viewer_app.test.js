// Unit tests for the viewer's pure logic (viewer/app.js).
// Run from the repository root with:  node --test tests/viewer_app.test.js
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const V = require("../viewer/app.js");

const SAMPLE = path.join(__dirname, "..", "viewer", "sample");
const read = (name) => fs.readFileSync(path.join(SAMPLE, name), "utf8");

function finding(overrides) {
  return Object.assign(
    {
      voucher_id: "SYN-V-000001",
      rule_id: "TAX_MISCALC",
      error_code: "E02",
      severity: "error",
      message: "m",
      evidence: { tolerance_fen: 1 },
    },
    overrides,
  );
}

test("detects each CLI sample's kind from top-level keys", () => {
  const expected = {
    "run.json": "run",
    "run_a.json": "run",
    "run_b.json": "run",
    "run_empty.json": "run",
    "run_large.json": "run",
    "run_untrusted_text.json": "run",
    "eval.json": "eval",
    "eval_partial.json": "eval",
    "eval_empty.json": "eval",
    "diff.json": "diff",
    "diff_empty.json": "diff",
  };
  for (const [name, kind] of Object.entries(expected)) {
    const loaded = V.parseDocument(read(name), name);
    assert.equal(loaded.kind, kind, name);
    assert.equal(loaded.name, name);
  }
});

test("detectKind rejects non-objects and unknown shapes", () => {
  assert.equal(V.detectKind(null), null);
  assert.equal(V.detectKind([]), null);
  assert.equal(V.detectKind("run"), null);
  assert.equal(V.detectKind({ hello: 1 }), null);
  assert.equal(V.detectKind({ run_id: "x", findings: [] }), null);
});

test("a document with the top-level keys of two kinds is rejected, not guessed", () => {
  const run = JSON.parse(read("run.json"));
  const ev = JSON.parse(read("eval.json"));
  const diff = JSON.parse(read("diff.json"));
  const ambiguous = [
    Object.assign({}, run, ev), // run + eval keys
    Object.assign({}, run, diff), // run + diff keys
    Object.assign({}, ev, diff), // eval + diff keys
    Object.assign({}, run, ev, diff), // all three
  ];
  for (const doc of ambiguous) {
    assert.equal(V.detectKind(doc), null);
    assert.throws(
      () => V.parseDocument(JSON.stringify(doc), "mixed.json"),
      (err) =>
        err instanceof V.ViewerError &&
        /^mixed\.json: valid JSON, but not a ledgerlint run, eval, or diff document\./.test(err.message),
    );
  }
});

test("invalid JSON gives a clear message naming the file", () => {
  assert.throws(
    () => V.parseDocument(read("broken.json"), "broken.json"),
    (err) => err instanceof V.ViewerError && /^broken\.json: this is not valid JSON \(/.test(err.message),
  );
});

test("empty files and wrong shapes give clear messages", () => {
  assert.throws(() => V.parseDocument("  \n", "e.json"), /e\.json: the file is empty\./);
  assert.throws(
    () => V.parseDocument(read("not_ledgerlint.json"), "not_ledgerlint.json"),
    /valid JSON, but not a ledgerlint run, eval, or diff document.*found top-level keys: hello, items\./,
  );
  assert.throws(() => V.parseDocument("[1,2]", "a.json"), /found a JSON array\./);
  assert.throws(() => V.parseDocument("null", "n.json"), /found a JSON null\./);
});

test("contract violations inside a recognised document are reported", () => {
  const run = JSON.parse(read("run.json"));
  run.findings[1].evidence = "oops";
  delete run.findings[2].severity;
  assert.throws(
    () => V.parseDocument(JSON.stringify(run), "r.json"),
    /looks like a run \(findings\) document but does not match.*findings\[1\]\.evidence.*findings\[2\]\.severity/,
  );
  const ev = JSON.parse(read("eval.json"));
  ev.overall.precision = "1.0";
  assert.throws(() => V.parseDocument(JSON.stringify(ev), "e.json"), /overall\.precision must be a number or null/);
  const diff = JSON.parse(read("diff.json"));
  diff.changed_details[0].after = null;
  diff.input_changed = "no";
  assert.throws(
    () => V.parseDocument(JSON.stringify(diff), "d.json"),
    /input_changed is not a boolean.*changed_details\[0\]\.after is not an object/,
  );
});

test("filterFindings combines code, severity and case-insensitive voucher search", () => {
  const items = [
    finding({ voucher_id: "SYN-V-000101", error_code: "E01", severity: "error" }),
    finding({ voucher_id: "SYN-V-000102", error_code: "E02", severity: "warn" }),
    finding({ voucher_id: "SYN-V-000203", error_code: "E02", severity: "error" }),
  ];
  assert.equal(V.filterFindings(items, {}).length, 3);
  assert.deepEqual(V.filterFindings(items, { errorCode: "E02" }).map((f) => f.voucher_id), ["SYN-V-000102", "SYN-V-000203"]);
  assert.deepEqual(V.filterFindings(items, { severity: "warn" }).map((f) => f.voucher_id), ["SYN-V-000102"]);
  assert.deepEqual(V.filterFindings(items, { voucherQuery: "  v-0001 " }).map((f) => f.voucher_id), ["SYN-V-000101", "SYN-V-000102"]);
  assert.deepEqual(V.filterFindings(items, { errorCode: "E02", severity: "error", voucherQuery: "203" }).map((f) => f.voucher_id), ["SYN-V-000203"]);
  assert.equal(V.filterFindings(items, { errorCode: "E09" }).length, 0);
  assert.equal(V.filterFindings([], { errorCode: "E01" }).length, 0);
});

test("filtering the large sample is fast and order-preserving", () => {
  const { doc } = V.parseDocument(read("run_large.json"), "run_large.json");
  assert.ok(doc.findings.length >= 5000);
  const t0 = process.hrtime.bigint();
  const out = V.filterFindings(doc.findings, { errorCode: "E03", voucherQuery: "1" });
  const ms = Number(process.hrtime.bigint() - t0) / 1e6;
  assert.ok(ms < 200, `took ${ms} ms`);
  const expected = doc.findings.filter((f) => f.error_code === "E03" && f.voucher_id.includes("1"));
  assert.deepEqual(out, expected);
});

test("paginate clamps pages and computes windows", () => {
  assert.deepEqual(V.paginate(0, 1, 50), { page: 1, pageCount: 1, start: 0, end: 0 });
  assert.deepEqual(V.paginate(120, 3, 50), { page: 3, pageCount: 3, start: 100, end: 120 });
  assert.deepEqual(V.paginate(120, 99, 50), { page: 3, pageCount: 3, start: 100, end: 120 });
  assert.deepEqual(V.paginate(120, -4, 50), { page: 1, pageCount: 3, start: 0, end: 50 });
  assert.deepEqual(V.paginate(5288, 2, 50), { page: 2, pageCount: 106, start: 50, end: 100 });
});

test("null metrics render as n/a and have no bar, distinct from zero", () => {
  assert.equal(V.formatMetric(null), "n/a");
  assert.equal(V.formatMetric(undefined), "n/a");
  assert.equal(V.formatMetric(0), "0.000");
  assert.equal(V.formatMetric(0.8285714285714286), "0.829");
  assert.equal(V.barFraction(null), null);
  assert.equal(V.barFraction(0), 0);
  assert.equal(V.barFraction(1.7), 1);
  assert.equal(V.barFraction(NaN), null);
  const { doc } = V.parseDocument(read("eval_partial.json"), "eval_partial.json");
  const e04 = V.evalRows(doc).find((r) => r.code === "E04");
  assert.equal(V.formatMetric(e04.metrics.precision), "n/a");
});

test("pairChanges reports severity, message and evidence differences", () => {
  const before = finding({ evidence: { tolerance_fen: 1, nested: { a: [1, 2] }, gone: true } });
  const after = finding({ severity: "warn", message: "m2", evidence: { nested: { a: [1, 2] }, tolerance_fen: 2, added: null } });
  assert.deepEqual(V.pairChanges(before, after), [
    { field: "severity", before: "error", after: "warn" },
    { field: "message", before: "m", after: "m2" },
    { field: "evidence.added", before: undefined, after: null },
    { field: "evidence.gone", before: true, after: undefined },
    { field: "evidence.tolerance_fen", before: 1, after: 2 },
  ]);
  assert.deepEqual(V.pairChanges(before, before), []);
  // Key order inside evidence is not semantic.
  assert.deepEqual(V.pairChanges(finding({ evidence: { a: { x: 1, y: 2 } } }), finding({ evidence: { a: { y: 2, x: 1 } } })), []);
});

test("diff sample exposes all four arrays with before/after pairs", () => {
  const { doc } = V.parseDocument(read("diff.json"), "diff.json");
  assert.ok(doc.added.length > 0 && doc.removed.length > 0);
  assert.ok(doc.changed_severity.length > 0 && doc.changed_details.length > 0);
  for (const pair of doc.changed_severity) {
    assert.notEqual(pair.before.severity, pair.after.severity);
    assert.equal(V.pairChanges(pair.before, pair.after)[0].field, "severity");
  }
  for (const pair of doc.changed_details) {
    assert.equal(pair.before.severity, pair.after.severity);
    assert.ok(V.pairChanges(pair.before, pair.after).length > 0);
  }
});

test("severityOptions always offers error and warn", () => {
  assert.deepEqual(V.severityOptions([]), ["error", "warn"]);
  assert.deepEqual(V.severityOptions([finding({ severity: "info" }), finding({ severity: "warn" })]), ["error", "warn", "info"]);
});

test("helpers: distinctValues, countBy, shortValue, canonicalJson", () => {
  const items = [finding({ error_code: "E03" }), finding({ error_code: "E01" }), finding({ error_code: "E03" })];
  assert.deepEqual(V.distinctValues(items, "error_code"), ["E01", "E03"]);
  assert.deepEqual(V.countBy(items, "error_code"), { E03: 2, E01: 1 });
  assert.equal(V.shortValue(undefined), "(absent)");
  assert.equal(V.shortValue("<script>&"), '"<script>&"');
  assert.equal(V.shortValue("x".repeat(100), 10).length, 10);
  assert.equal(V.canonicalJson({ b: 1, a: [null, { d: 1, c: 2 }] }), '{"a":[null,{"c":2,"d":1}],"b":1}');
});

test("untrusted sample keeps markup characters as plain data", () => {
  const { doc } = V.parseDocument(read("run_untrusted_text.json"), "u.json");
  assert.match(doc.findings[0].message, /<script>alert\("message"\)<\/script> & <b>/);
  assert.equal(V.filterFindings(doc.findings, { voucherQuery: "<SCRIPT>" }).length, 1);
});

test("decodeBytes handles UTF-8 (with or without BOM) and UTF-16 by BOM", () => {
  const text = read("eval.json");
  const utf8 = Buffer.from(text, "utf8");
  const bom8 = Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), utf8]);
  const le = Buffer.concat([Buffer.from([0xff, 0xfe]), Buffer.from(text, "utf16le")]);
  const be = Buffer.from(le);
  be.swap16();
  for (const bytes of [utf8, bom8, le, be]) {
    assert.equal(V.parseDocument(V.decodeBytes(new Uint8Array(bytes)), "e.json").kind, "eval");
  }
});
