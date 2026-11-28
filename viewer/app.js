/*
 * ledgerlint report viewer — read-only, local, no network.
 *
 * The file has two parts:
 *   1. A pure "core" (parsing, kind detection, validation, filtering,
 *      pagination, formatting). It has no DOM dependency and is exported for
 *      Node (`require("./viewer/app.js")`) so it can be unit tested.
 *   2. A DOM layer that renders the core's results. All data values are
 *      written with text nodes (textContent / createTextNode); data is never
 *      parsed as HTML, because messages and evidence are untrusted input.
 */
(function (root, factory) {
  "use strict";
  var core = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = core;
  } else {
    root.LedgerlintViewer = core;
    if (typeof document !== "undefined") {
      core.startViewer(document);
    }
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  /* ------------------------------------------------------------------ */
  /* Core                                                                */
  /* ------------------------------------------------------------------ */

  /** Required top-level keys per document kind (from the CLI --json output contract). */
  var KIND_KEYS = {
    run: [
      "run_id",
      "created_at",
      "input_hash",
      "rulepack_hash",
      "rulepack_version",
      "tool_version",
      "findings",
    ],
    eval: ["run_id", "clean_vouchers", "per_code", "overall"],
    diff: [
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
  };

  var KIND_LABELS = {
    run: "run (findings)",
    eval: "evaluation",
    diff: "run diff",
  };

  var FINDING_STRING_FIELDS = [
    "voucher_id",
    "rule_id",
    "error_code",
    "severity",
    "message",
  ];
  var METRIC_COUNTS = ["tp", "fp", "fn"];
  var METRIC_RATIOS = ["precision", "recall", "f1", "false_positive_rate"];
  var MAX_REPORTED_PROBLEMS = 5;

  /** An error whose message is safe and meant to be shown to the user. */
  function ViewerError(message) {
    this.name = "ViewerError";
    this.message = message;
  }
  ViewerError.prototype = Object.create(Error.prototype);
  ViewerError.prototype.constructor = ViewerError;

  function isPlainObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  }

  /**
   * Detect the document kind ("run", "eval", "diff") from its top-level keys.
   * Returns null when the value is not an object or matches no kind (or
   * ambiguously matches more than one).
   */
  function detectKind(doc) {
    if (!isPlainObject(doc)) {
      return null;
    }
    var matches = Object.keys(KIND_KEYS).filter(function (kind) {
      return KIND_KEYS[kind].every(function (key) {
        return hasOwn(doc, key);
      });
    });
    return matches.length === 1 ? matches[0] : null;
  }

  function checkFinding(value, where, problems) {
    if (!isPlainObject(value)) {
      problems.push(where + " is not an object");
      return;
    }
    FINDING_STRING_FIELDS.forEach(function (field) {
      if (typeof value[field] !== "string") {
        problems.push(where + "." + field + " is missing or not a string");
      }
    });
    if (!isPlainObject(value.evidence)) {
      problems.push(where + ".evidence is missing or not an object");
    }
  }

  function checkFindingList(value, where, problems) {
    if (!Array.isArray(value)) {
      problems.push(where + " is not an array");
      return;
    }
    for (var i = 0; i < value.length; i++) {
      if (problems.length > MAX_REPORTED_PROBLEMS) {
        return;
      }
      checkFinding(value[i], where + "[" + i + "]", problems);
    }
  }

  function checkMetrics(value, where, problems) {
    if (!isPlainObject(value)) {
      problems.push(where + " is not an object");
      return;
    }
    METRIC_COUNTS.forEach(function (field) {
      checkCount(value[field], where + "." + field, problems);
    });
    METRIC_RATIOS.forEach(function (field) {
      var v = value[field];
      if (!(v === null || (typeof v === "number" && isFinite(v) && v >= 0 && v <= 1))) {
        problems.push(where + "." + field + " must be a number from 0 to 1, or null");
      }
    });
  }

  function isCount(value) {
    return typeof value === "number" && Number.isInteger(value) && value >= 0;
  }

  function checkCount(value, where, problems) {
    if (!isCount(value)) {
      problems.push(where + " is missing or not a non-negative integer");
    }
  }

  function checkStrings(doc, fields, problems) {
    fields.forEach(function (field) {
      if (typeof doc[field] !== "string") {
        problems.push(field + " is not a string");
      }
    });
  }

  /**
   * Validate a document of a known kind against the contract.
   * Returns a list of human-readable problems (empty when valid).
   */
  function validateDocument(kind, doc) {
    var problems = [];
    if (kind === "run") {
      checkStrings(doc, ["run_id", "created_at", "input_hash", "rulepack_hash", "tool_version"], problems);
      if (!Number.isInteger(doc.rulepack_version)) {
        problems.push("rulepack_version is not an integer");
      }
      checkFindingList(doc.findings, "findings", problems);
    } else if (kind === "eval") {
      checkStrings(doc, ["run_id"], problems);
      checkCount(doc.clean_vouchers, "clean_vouchers", problems);
      if (!isPlainObject(doc.per_code)) {
        problems.push("per_code is not an object");
      } else {
        Object.keys(doc.per_code).forEach(function (code) {
          checkMetrics(doc.per_code[code], "per_code." + code, problems);
        });
      }
      checkMetrics(doc.overall, "overall", problems);
    } else if (kind === "diff") {
      checkStrings(doc, ["run_a", "run_b"], problems);
      ["input_changed", "rulepack_changed"].forEach(function (field) {
        if (typeof doc[field] !== "boolean") {
          problems.push(field + " is not a boolean");
        }
      });
      if (
        !Array.isArray(doc.changed_rule_ids) ||
        !doc.changed_rule_ids.every(function (v) {
          return typeof v === "string";
        })
      ) {
        problems.push("changed_rule_ids is not an array of strings");
      }
      checkFindingList(doc.added, "added", problems);
      checkFindingList(doc.removed, "removed", problems);
      ["changed_severity", "changed_details"].forEach(function (field) {
        var list = doc[field];
        if (!Array.isArray(list)) {
          problems.push(field + " is not an array");
          return;
        }
        for (var i = 0; i < list.length; i++) {
          if (problems.length > MAX_REPORTED_PROBLEMS) {
            return;
          }
          var where = field + "[" + i + "]";
          if (!isPlainObject(list[i])) {
            problems.push(where + " is not an object");
            continue;
          }
          checkFinding(list[i].before, where + ".before", problems);
          checkFinding(list[i].after, where + ".after", problems);
        }
      });
    }
    return problems;
  }

  /**
   * Decode file bytes to text. UTF-16 (LE/BE) is chosen by its byte-order
   * mark, as written by Windows PowerShell 5.1 redirection; everything else
   * is decoded as UTF-8 (a UTF-8 BOM is dropped).
   */
  function decodeBytes(bytes) {
    var encoding = "utf-8";
    if (bytes.length >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
      encoding = "utf-16le";
    } else if (bytes.length >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) {
      encoding = "utf-16be";
    }
    return new TextDecoder(encoding).decode(bytes);
  }

  /**
   * Parse file text into {name, kind, doc}. Throws ViewerError with a clear,
   * user-facing message for empty files, invalid JSON, unknown document
   * shapes, and contract violations.
   */
  function parseDocument(text, name) {
    var label = name || "File";
    if (typeof text !== "string" || text.trim() === "") {
      throw new ViewerError(label + ": the file is empty.");
    }
    var doc;
    try {
      doc = JSON.parse(text);
    } catch (err) {
      throw new ViewerError(
        label + ": this is not valid JSON (" + String(err.message) + ").",
      );
    }
    var kind = detectKind(doc);
    if (kind === null) {
      var found = isPlainObject(doc)
        ? "top-level keys: " + (Object.keys(doc).slice(0, 10).join(", ") || "(none)")
        : "a JSON " + (Array.isArray(doc) ? "array" : doc === null ? "null" : typeof doc);
      throw new ViewerError(
        label +
          ": valid JSON, but not a ledgerlint run, eval, or diff document. " +
          "Expected the output of `ledgerlint run --json`, `ledgerlint eval --json`, " +
          "or `ledgerlint diff --json`; found " +
          found +
          ".",
      );
    }
    var problems = validateDocument(kind, doc);
    if (problems.length > 0) {
      var shown = problems.slice(0, MAX_REPORTED_PROBLEMS).join("; ");
      var more = problems.length > MAX_REPORTED_PROBLEMS ? "; …" : "";
      throw new ViewerError(
        label +
          ": looks like a " +
          KIND_LABELS[kind] +
          " document but does not match the expected format: " +
          shown +
          more +
          ".",
      );
    }
    return { name: label, kind: kind, doc: doc };
  }

  /** Sorted distinct values of one string field across findings. */
  function distinctValues(findings, field) {
    var seen = Object.create(null);
    findings.forEach(function (f) {
      seen[f[field]] = true;
    });
    return Object.keys(seen).sort();
  }

  /**
   * Filter findings by exact error code, exact severity, and a
   * case-insensitive voucher-id substring. Empty criteria match everything.
   * Original order is preserved.
   */
  function filterFindings(findings, criteria) {
    var c = criteria || {};
    var code = c.errorCode || "";
    var severity = c.severity || "";
    var query = (c.voucherQuery || "").trim().toLowerCase();
    return findings.filter(function (f) {
      if (code && f.error_code !== code) {
        return false;
      }
      if (severity && f.severity !== severity) {
        return false;
      }
      if (query && f.voucher_id.toLowerCase().indexOf(query) === -1) {
        return false;
      }
      return true;
    });
  }

  /**
   * Compute a page window. `page` is 1-based and is clamped into range.
   * Returns {page, pageCount, start, end} where items[start:end] is the page.
   */
  function paginate(total, page, pageSize) {
    var size = Math.max(1, Math.floor(pageSize) || 1);
    var pageCount = Math.max(1, Math.ceil(total / size));
    var p = Math.min(Math.max(1, Math.floor(page) || 1), pageCount);
    var start = (p - 1) * size;
    return {
      page: p,
      pageCount: pageCount,
      start: start,
      end: Math.min(start + size, total),
    };
  }

  /**
   * Severity filter options: the contract's "error" and "warn" always, plus
   * any other severities present in the data (sorted).
   */
  function severityOptions(findings) {
    var extra = distinctValues(findings, "severity").filter(function (v) {
      return v !== "error" && v !== "warn";
    });
    return ["error", "warn"].concat(extra);
  }

  /** Format a metric ratio for display; null/undefined render as "n/a". */
  function formatMetric(value) {
    if (value === null || value === undefined || typeof value !== "number") {
      return "n/a";
    }
    return value.toFixed(3);
  }

  /**
   * Bar length (0..1) for a metric ratio, or null when there is no value.
   * A null result means "draw no bar", which is distinct from a real 0.
   */
  function barFraction(value) {
    if (value === null || value === undefined || typeof value !== "number") {
      return null;
    }
    if (!isFinite(value)) {
      return null;
    }
    return Math.min(1, Math.max(0, value));
  }

  /** JSON text with object keys sorted recursively (for stable comparison). */
  function canonicalJson(value) {
    if (Array.isArray(value)) {
      return "[" + value.map(canonicalJson).join(",") + "]";
    }
    if (isPlainObject(value)) {
      return (
        "{" +
        Object.keys(value)
          .sort()
          .map(function (k) {
            return JSON.stringify(k) + ":" + canonicalJson(value[k]);
          })
          .join(",") +
        "}"
      );
    }
    return JSON.stringify(value);
  }

  /**
   * List what differs between two findings of a pair: "severity",
   * "message", and each evidence key whose value differs. Each entry is
   * {field, before, after}; evidence keys are reported as "evidence.<key>".
   * Absent values are reported as undefined.
   */
  function pairChanges(before, after) {
    var changes = [];
    ["severity", "message"].forEach(function (field) {
      if (before[field] !== after[field]) {
        changes.push({ field: field, before: before[field], after: after[field] });
      }
    });
    var eb = isPlainObject(before.evidence) ? before.evidence : Object.create(null);
    var ea = isPlainObject(after.evidence) ? after.evidence : Object.create(null);
    var keys = Object.create(null);
    Object.keys(eb).forEach(function (k) {
      keys[k] = true;
    });
    Object.keys(ea).forEach(function (k) {
      keys[k] = true;
    });
    Object.keys(keys)
      .sort()
      .forEach(function (k) {
        var inB = hasOwn(eb, k);
        var inA = hasOwn(ea, k);
        if (inB !== inA || canonicalJson(eb[k]) !== canonicalJson(ea[k])) {
          changes.push({
            field: "evidence." + k,
            before: inB ? eb[k] : undefined,
            after: inA ? ea[k] : undefined,
          });
        }
      });
    return changes;
  }

  /** Short display text for a JSON value ("(absent)" for undefined). */
  function shortValue(value, maxLength) {
    var limit = maxLength || 60;
    var text = value === undefined ? "(absent)" : JSON.stringify(value);
    return text.length > limit ? text.slice(0, limit - 1) + "…" : text;
  }

  /** Eval table rows: one per error code, in the document's key order. */
  function evalRows(doc) {
    return Object.keys(doc.per_code).map(function (code) {
      return { code: code, metrics: doc.per_code[code] };
    });
  }

  /**
   * Counts of findings per value of `field`, as an object with no prototype
   * (so values such as "constructor" or "__proto__" are ordinary keys).
   */
  function countBy(findings, field) {
    var counts = Object.create(null);
    findings.forEach(function (f) {
      counts[f[field]] = (counts[f[field]] || 0) + 1;
    });
    return counts;
  }

  /* ------------------------------------------------------------------ */
  /* DOM layer                                                           */
  /* ------------------------------------------------------------------ */

  var SVG_NS = "http://www.w3.org/2000/svg"; // XML namespace name, not a request
  var PAGE_SIZES = [25, 50, 100, 250];
  var DEFAULT_PAGE_SIZE = 50;

  /**
   * Create an element. `children` may contain Nodes or strings; strings
   * become text nodes, so they are never interpreted as markup.
   */
  function h(doc, tag, attrs, children) {
    var node = doc.createElement(tag);
    setAttrs(node, attrs);
    appendAll(doc, node, children);
    return node;
  }

  function s(doc, tag, attrs, children) {
    var node = doc.createElementNS(SVG_NS, tag);
    setAttrs(node, attrs);
    appendAll(doc, node, children);
    return node;
  }

  function setAttrs(node, attrs) {
    if (!attrs) {
      return;
    }
    Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v === false || v === null || v === undefined) {
        return;
      }
      node.setAttribute(k, v === true ? "" : String(v));
    });
  }

  function appendAll(doc, node, children) {
    if (children === undefined || children === null) {
      return;
    }
    (Array.isArray(children) ? children : [children]).forEach(function (c) {
      if (c === null || c === undefined || c === false) {
        return;
      }
      node.appendChild(typeof c === "string" || typeof c === "number" ? doc.createTextNode(String(c)) : c);
    });
  }

  /** Start the viewer on a document: wire up loading, views, and panels. */
  function startViewer(doc) {
    if (doc.readyState === "loading") {
      doc.addEventListener("DOMContentLoaded", function () {
        initViewer(doc);
      });
    } else {
      initViewer(doc);
    }
  }

  function initViewer(doc) {
    var $ = function (id) {
      return doc.getElementById(id);
    };
    var state = {
      run: null,
      eval: null,
      diff: null,
      view: "findings",
      filters: { errorCode: "", severity: "", voucherQuery: "" },
      tables: {},
    };

    /* ---------- loading ---------- */

    var messages = $("messages");
    var loadedList = $("loaded-list");

    function showError(text) {
      messages.appendChild(h(doc, "p", { class: "error" }, text));
    }

    function describe(loaded) {
      var d = loaded.doc;
      if (loaded.kind === "run") {
        return d.findings.length + " findings";
      }
      if (loaded.kind === "eval") {
        return Object.keys(d.per_code).length + " error codes";
      }
      return (
        d.added.length + " added, " + d.removed.length + " removed, " +
        d.changed_severity.length + " severity changes, " +
        d.changed_details.length + " detail changes"
      );
    }

    function renderLoadedList() {
      loadedList.replaceChildren();
      ["run", "eval", "diff"].forEach(function (kind) {
        var loaded = state[kind];
        if (!loaded) {
          return;
        }
        loadedList.appendChild(
          h(doc, "li", null, [
            h(doc, "strong", null, loaded.name),
            " — detected " + KIND_LABELS[kind] + " document (" + describe(loaded) + ")",
          ]),
        );
      });
    }

    function acceptDocument(loaded) {
      state[loaded.kind] = loaded;
      if (loaded.kind === "run") {
        state.filters = { errorCode: "", severity: "", voucherQuery: "" };
        $("filter-voucher").value = "";
        resetTable("findings");
      }
      if (loaded.kind === "diff") {
        ["added", "removed", "changed_severity", "changed_details"].forEach(resetTable);
      }
    }

    function loadFiles(fileList) {
      var files = Array.prototype.slice.call(fileList || []);
      if (files.length === 0) {
        return;
      }
      messages.replaceChildren();
      var lastKind = null;
      var chain = Promise.resolve();
      files.forEach(function (file) {
        chain = chain.then(function () {
          return file.arrayBuffer().then(
            function (buffer) {
              try {
                var loaded = parseDocument(decodeBytes(new Uint8Array(buffer)), file.name);
                acceptDocument(loaded);
                lastKind = loaded.kind;
              } catch (err) {
                showError(err instanceof ViewerError ? err.message : file.name + ": " + String(err));
              }
            },
            function (err) {
              showError(file.name + ": the file could not be read (" + String(err) + ").");
            },
          );
        });
      });
      chain.then(function () {
        renderLoadedList();
        if (lastKind) {
          setView(lastKind === "run" ? "findings" : lastKind);
        } else {
          renderAll();
        }
      });
    }

    $("file-input").addEventListener("change", function (event) {
      loadFiles(event.target.files);
      event.target.value = "";
    });

    var dropZone = $("drop-zone");
    var dragDepth = 0;
    doc.addEventListener("dragenter", function (event) {
      event.preventDefault();
      dragDepth++;
      dropZone.classList.add("dragging");
    });
    doc.addEventListener("dragleave", function () {
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) {
        dropZone.classList.remove("dragging");
      }
    });
    doc.addEventListener("dragover", function (event) {
      event.preventDefault();
    });
    doc.addEventListener("drop", function (event) {
      event.preventDefault();
      dragDepth = 0;
      dropZone.classList.remove("dragging");
      if (event.dataTransfer) {
        loadFiles(event.dataTransfer.files);
      }
    });

    /* ---------- view switching ---------- */

    var VIEWS = ["findings", "eval", "diff"];

    function setView(view) {
      state.view = view;
      VIEWS.forEach(function (v) {
        $("view-" + v).hidden = v !== view;
        $("tab-" + v).setAttribute("aria-pressed", v === view ? "true" : "false");
      });
      closeEvidence();
      renderAll();
    }

    VIEWS.forEach(function (v) {
      $("tab-" + v).addEventListener("click", function () {
        setView(v);
      });
    });

    /* ---------- paged tables ---------- */

    function resetTable(key) {
      state.tables[key] = { page: 1, pageSize: DEFAULT_PAGE_SIZE };
    }

    function tableState(key) {
      if (!state.tables[key]) {
        resetTable(key);
      }
      return state.tables[key];
    }

    /**
     * Render one paginated table into `host`.
     * spec: {key, caption, columns: [{header, cell(row, index) -> Node|string}],
     *        rows, emptyText, rerender}
     */
    function renderPagedTable(host, spec) {
      host.replaceChildren();
      var ts = tableState(spec.key);
      if (spec.rows.length === 0) {
        host.appendChild(h(doc, "p", { class: "empty" }, spec.emptyText));
        return;
      }
      var win = paginate(spec.rows.length, ts.page, ts.pageSize);
      ts.page = win.page;

      var thead = h(doc, "thead", null,
        h(doc, "tr", null, spec.columns.map(function (col) {
          return h(doc, "th", { scope: "col" }, col.header);
        })));
      var tbody = h(doc, "tbody");
      for (var i = win.start; i < win.end; i++) {
        var row = spec.rows[i];
        var tr = h(doc, "tr");
        spec.columns.forEach(function (col, ci) {
          var content = col.cell(row, i);
          tr.appendChild(h(doc, ci === 0 ? "th" : "td", ci === 0 ? { scope: "row" } : null, content));
        });
        tbody.appendChild(tr);
      }
      host.appendChild(
        h(doc, "div", { class: "table-wrap" },
          h(doc, "table", null, [h(doc, "caption", null, spec.caption), thead, tbody])),
      );
      host.appendChild(pager(spec, ts, win));
    }

    function pager(spec, ts, win) {
      var total = spec.rows.length;
      var prev = h(doc, "button", { type: "button", disabled: win.page <= 1 }, "‹ Previous");
      var next = h(doc, "button", { type: "button", disabled: win.page >= win.pageCount }, "Next ›");
      prev.addEventListener("click", function () {
        ts.page = win.page - 1;
        spec.rerender();
      });
      next.addEventListener("click", function () {
        ts.page = win.page + 1;
        spec.rerender();
      });
      var sizeId = "page-size-" + spec.key;
      var sizeSelect = h(doc, "select", { id: sizeId },
        PAGE_SIZES.map(function (n) {
          return h(doc, "option", { value: n, selected: n === ts.pageSize }, String(n));
        }));
      sizeSelect.addEventListener("change", function () {
        ts.pageSize = Number(sizeSelect.value);
        ts.page = 1;
        spec.rerender();
      });
      var status = "Rows " + (win.start + 1) + "–" + win.end + " of " + total +
        " · page " + win.page + " of " + win.pageCount;
      return h(doc, "nav", { class: "pager", "aria-label": spec.caption + " pages" }, [
        prev,
        h(doc, "span", { class: "pager-status" }, status),
        next,
        h(doc, "label", { for: sizeId }, "Rows per page"),
        sizeSelect,
      ]);
    }

    function severityBadge(severity) {
      return h(doc, "span", { class: "sev sev-" + (severity === "error" ? "error" : severity === "warn" ? "warn" : "other") }, severity);
    }

    function evidenceButton(label, onClick) {
      var btn = h(doc, "button", { type: "button", class: "link-button" }, label);
      btn.addEventListener("click", function () {
        onClick(btn);
      });
      return btn;
    }

    function findingColumns(sourceLabel) {
      return [
        { header: "#", cell: function (_f, i) { return String(i + 1); } },
        { header: "Voucher", cell: function (f) { return h(doc, "code", null, f.voucher_id); } },
        { header: "Rule", cell: function (f) { return f.rule_id; } },
        { header: "Code", cell: function (f) { return f.error_code; } },
        { header: "Severity", cell: function (f) { return severityBadge(f.severity); } },
        { header: "Message", cell: function (f) { return f.message; } },
        {
          header: "Evidence",
          cell: function (f) {
            return evidenceButton("Show evidence", function (btn) {
              openEvidence(sourceLabel, f, null, btn);
            });
          },
        },
      ];
    }

    /* ---------- evidence panel ---------- */

    var panel = $("evidence-panel");
    var panelBody = $("evidence-body");
    var panelTitle = $("evidence-title");
    var returnFocus = null;

    function identityList(f) {
      var dl = h(doc, "dl", { class: "meta" });
      [["Voucher", f.voucher_id], ["Rule", f.rule_id], ["Error code", f.error_code], ["Severity", f.severity], ["Message", f.message]]
        .forEach(function (pair) {
          dl.appendChild(h(doc, "dt", null, pair[0]));
          dl.appendChild(h(doc, "dd", null, pair[1]));
        });
      return dl;
    }

    function jsonBlock(value) {
      return h(doc, "pre", { class: "json", tabindex: "0" }, JSON.stringify(value, null, 2));
    }

    function openEvidence(source, finding, after, trigger) {
      panelBody.replaceChildren();
      returnFocus = trigger || null;
      panelTitle.textContent = "Evidence — " + source;
      if (after) {
        var changes = pairChanges(finding, after);
        var ul = h(doc, "ul", { class: "changes" }, changes.map(function (c) {
          return h(doc, "li", null, [
            h(doc, "code", null, c.field), ": ",
            h(doc, "span", { class: "before" }, shortValue(c.before, 200)), " → ",
            h(doc, "span", { class: "after" }, shortValue(c.after, 200)),
          ]);
        }));
        panelBody.appendChild(h(doc, "h4", null, "What changed"));
        panelBody.appendChild(changes.length ? ul : h(doc, "p", null, "No field differences."));
        panelBody.appendChild(h(doc, "div", { class: "pair" }, [
          h(doc, "section", { "aria-label": "Before" }, [h(doc, "h4", null, "Before (run A)"), identityList(finding), jsonBlock(finding.evidence)]),
          h(doc, "section", { "aria-label": "After" }, [h(doc, "h4", null, "After (run B)"), identityList(after), jsonBlock(after.evidence)]),
        ]));
      } else {
        panelBody.appendChild(identityList(finding));
        panelBody.appendChild(h(doc, "h4", null, "Evidence JSON"));
        panelBody.appendChild(jsonBlock(finding.evidence));
      }
      panel.hidden = false;
      panelTitle.focus();
    }

    function closeEvidence() {
      if (panel.hidden) {
        return;
      }
      panel.hidden = true;
      panelBody.replaceChildren();
      if (returnFocus && doc.body.contains(returnFocus)) {
        returnFocus.focus();
      }
      returnFocus = null;
    }

    $("evidence-close").addEventListener("click", closeEvidence);
    doc.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        closeEvidence();
      }
    });

    /* ---------- findings view ---------- */

    function metaList(host, pairs) {
      host.replaceChildren();
      pairs.forEach(function (pair) {
        host.appendChild(h(doc, "dt", null, pair[0]));
        host.appendChild(h(doc, "dd", null, pair[1]));
      });
    }

    function fillSelect(select, values, current, allLabel) {
      select.replaceChildren(h(doc, "option", { value: "" }, allLabel));
      values.forEach(function (v) {
        select.appendChild(h(doc, "option", { value: v, selected: v === current }, v));
      });
      select.value = values.indexOf(current) === -1 ? "" : current;
    }

    function renderFindings() {
      var host = $("findings-content");
      var empty = $("findings-empty");
      if (!state.run) {
        host.hidden = true;
        empty.hidden = false;
        return;
      }
      empty.hidden = true;
      host.hidden = false;
      var d = state.run.doc;
      var bySeverity = countBy(d.findings, "severity");
      metaList($("run-meta"), [
        ["File", state.run.name],
        ["Run ID", d.run_id],
        ["Created (UTC)", String(d.created_at)],
        ["Rule pack version", String(d.rulepack_version)],
        ["Tool version", String(d.tool_version)],
        ["Input hash", String(d.input_hash)],
        ["Rule pack hash", String(d.rulepack_hash)],
        ["Findings", d.findings.length + (d.findings.length ? " (" + Object.keys(bySeverity).sort().map(function (k) { return k + ": " + bySeverity[k]; }).join(", ") + ")" : "")],
      ]);
      fillSelect($("filter-code"), distinctValues(d.findings, "error_code"), state.filters.errorCode, "All codes");
      fillSelect($("filter-severity"), severityOptions(d.findings), state.filters.severity, "All severities");
      state.filters.errorCode = $("filter-code").value;
      state.filters.severity = $("filter-severity").value;

      var rows = filterFindings(d.findings, state.filters);
      var filtered = rows.length !== d.findings.length;
      $("findings-count").textContent = d.findings.length === 0
        ? "This run has no findings."
        : rows.length + " of " + d.findings.length + " findings shown" + (filtered ? " (filtered)" : "") + ".";
      renderPagedTable($("findings-table"), {
        key: "findings",
        caption: "Findings in run " + d.run_id,
        columns: findingColumns("run " + d.run_id),
        rows: rows,
        emptyText: d.findings.length === 0 ? "No findings to show." : "No findings match the current filters.",
        rerender: renderFindings,
      });
    }

    function onFilterChange() {
      state.filters = {
        errorCode: $("filter-code").value,
        severity: $("filter-severity").value,
        voucherQuery: $("filter-voucher").value,
      };
      tableState("findings").page = 1;
      renderFindings();
    }

    $("findings-filters").addEventListener("submit", function (event) {
      event.preventDefault();
    });
    $("filter-code").addEventListener("change", onFilterChange);
    $("filter-severity").addEventListener("change", onFilterChange);
    $("filter-voucher").addEventListener("input", onFilterChange);
    $("filter-reset").addEventListener("click", function () {
      $("filter-code").value = "";
      $("filter-severity").value = "";
      $("filter-voucher").value = "";
      onFilterChange();
    });

    /* ---------- eval view ---------- */

    function metricCells(m) {
      return [String(m.tp), String(m.fp), String(m.fn)].concat(
        METRIC_RATIOS.map(function (k) {
          return formatMetric(m[k]);
        }),
      );
    }

    function renderEval() {
      var host = $("eval-content");
      var empty = $("eval-empty");
      if (!state.eval) {
        host.hidden = true;
        empty.hidden = false;
        return;
      }
      empty.hidden = true;
      host.hidden = false;
      var d = state.eval.doc;
      var rows = evalRows(d);
      metaList($("eval-meta"), [
        ["File", state.eval.name],
        ["Run ID", d.run_id],
        ["Clean (unlabelled) vouchers", String(d.clean_vouchers)],
        ["Error codes", String(rows.length)],
      ]);
      var tbody = $("eval-tbody");
      tbody.replaceChildren();
      if (rows.length === 0) {
        tbody.appendChild(h(doc, "tr", null, h(doc, "td", { colspan: "8", class: "empty" }, "No error codes appear in the labels or the findings.")));
      }
      rows.forEach(function (r) {
        tbody.appendChild(rowFor(r.code, r.metrics, false));
      });
      var tfoot = $("eval-tfoot");
      tfoot.replaceChildren(rowFor("Overall", d.overall, true));
      renderChart(rows.concat([{ code: "Overall", metrics: d.overall }]));
    }

    function rowFor(label, m, isOverall) {
      var tr = h(doc, "tr", isOverall ? { class: "overall" } : null, h(doc, "th", { scope: "row" }, label));
      metricCells(m).forEach(function (text) {
        tr.appendChild(h(doc, "td", { class: text === "n/a" ? "num na" : "num" }, text));
      });
      return tr;
    }

    var CHART_METRICS = [
      { key: "precision", label: "Precision", cls: "bar-precision" },
      { key: "recall", label: "Recall", cls: "bar-recall" },
      { key: "f1", label: "F1", cls: "bar-f1" },
      { key: "false_positive_rate", label: "FP rate", cls: "bar-fpr" },
    ];

    function renderChart(rows) {
      var host = $("eval-chart");
      host.replaceChildren();
      var labelW = 110;
      var barMax = 360;
      var valueW = 70;
      var barH = 14;
      var gap = 4;
      var groupGap = 14;
      var groupH = CHART_METRICS.length * (barH + gap) + groupGap;
      var top = 28;
      var width = labelW + 80 + barMax + valueW;
      var height = top + rows.length * groupH;
      var x0 = labelW + 80;
      var svg = s(doc, "svg", {
        viewBox: "0 0 " + width + " " + height,
        width: width,
        height: height,
        role: "img",
        "aria-labelledby": "eval-chart-title",
        class: "chart",
      });
      svg.appendChild(s(doc, "title", { id: "eval-chart-title" }, "Precision, recall, F1 and false-positive rate per error code, on a 0 to 1 scale. Values that are not available are marked n/a and have no bar."));
      [0, 0.25, 0.5, 0.75, 1].forEach(function (t) {
        var x = x0 + t * barMax;
        svg.appendChild(s(doc, "line", { x1: x, x2: x, y1: top - 6, y2: height - groupGap / 2, class: "grid" }));
        svg.appendChild(s(doc, "text", { x: x, y: top - 10, "text-anchor": "middle", class: "axis" }, String(t)));
      });
      rows.forEach(function (r, gi) {
        var gy = top + gi * groupH;
        svg.appendChild(s(doc, "text", { x: 0, y: gy + barH, class: "group-label" }, r.code));
        CHART_METRICS.forEach(function (m, mi) {
          var y = gy + mi * (barH + gap);
          var v = r.metrics[m.key];
          var frac = barFraction(v);
          svg.appendChild(s(doc, "text", { x: labelW, y: y + barH - 3, class: "metric-label" }, m.label));
          if (frac === null) {
            svg.appendChild(s(doc, "rect", { x: x0, y: y, width: barMax, height: barH, class: "bar-na" }));
            svg.appendChild(s(doc, "text", { x: x0 + 6, y: y + barH - 3, class: "na-label" }, "n/a — no value"));
          } else {
            svg.appendChild(s(doc, "rect", { x: x0, y: y, width: Math.max(frac * barMax, 0), height: barH, class: "bar " + m.cls }));
            if (frac === 0) {
              svg.appendChild(s(doc, "line", { x1: x0, x2: x0, y1: y, y2: y + barH, class: "zero-tick" }));
            }
          }
          svg.appendChild(s(doc, "text", { x: x0 + barMax + 8, y: y + barH - 3, class: frac === null ? "value na" : "value" }, formatMetric(v)));
        });
      });
      host.appendChild(svg);
    }

    /* ---------- diff view ---------- */

    function changeSummaryCell(pair) {
      var changes = pairChanges(pair.before, pair.after);
      if (changes.length === 0) {
        return "—";
      }
      return h(doc, "ul", { class: "changes compact" }, changes.slice(0, 4).map(function (c) {
        return h(doc, "li", null, [
          h(doc, "code", null, c.field), ": ",
          h(doc, "span", { class: "before" }, shortValue(c.before)), " → ",
          h(doc, "span", { class: "after" }, shortValue(c.after)),
        ]);
      }).concat(changes.length > 4 ? [h(doc, "li", null, "… " + (changes.length - 4) + " more")] : []));
    }

    function pairColumns(kindLabel) {
      return [
        { header: "#", cell: function (_p, i) { return String(i + 1); } },
        { header: "Voucher", cell: function (p) { return h(doc, "code", null, p.before.voucher_id); } },
        { header: "Rule", cell: function (p) { return p.before.rule_id; } },
        { header: "Code", cell: function (p) { return p.before.error_code; } },
        {
          header: "Severity (before → after)",
          cell: function (p) {
            return h(doc, "span", null, [severityBadge(p.before.severity), " → ", severityBadge(p.after.severity)]);
          },
        },
        { header: "Changes (before → after)", cell: changeSummaryCell },
        {
          header: "Evidence",
          cell: function (p) {
            return evidenceButton("Compare", function (btn) {
              openEvidence(kindLabel, p.before, p.after, btn);
            });
          },
        },
      ];
    }

    function renderDiff() {
      var host = $("diff-content");
      var empty = $("diff-empty");
      if (!state.diff) {
        host.hidden = true;
        empty.hidden = false;
        return;
      }
      empty.hidden = true;
      host.hidden = false;
      var d = state.diff.doc;
      metaList($("diff-meta"), [
        ["File", state.diff.name],
        ["Run A (before)", d.run_a],
        ["Run B (after)", d.run_b],
        ["Input changed", d.input_changed ? "yes" : "no"],
        ["Rule pack changed", d.rulepack_changed ? "yes" : "no"],
        ["Changed rule IDs", d.changed_rule_ids.length ? d.changed_rule_ids.join(", ") : "none"],
      ]);
      var total = d.added.length + d.removed.length + d.changed_severity.length + d.changed_details.length;
      $("diff-summary").textContent = total === 0
        ? "No finding differences between these runs."
        : d.added.length + " added, " + d.removed.length + " removed, " +
          d.changed_severity.length + " with changed severity, " +
          d.changed_details.length + " with changed details.";
      var sections = [
        { key: "added", title: "Added findings (only in run B)", rows: d.added, columns: findingColumns("added in run B") },
        { key: "removed", title: "Removed findings (only in run A)", rows: d.removed, columns: findingColumns("removed from run A") },
        { key: "changed_severity", title: "Changed severity", rows: d.changed_severity, columns: pairColumns("severity change") },
        { key: "changed_details", title: "Changed details (same severity)", rows: d.changed_details, columns: pairColumns("detail change") },
      ];
      sections.forEach(function (sec) {
        var el = $("diff-" + sec.key);
        $("diff-" + sec.key + "-count").textContent = "(" + sec.rows.length + ")";
        renderPagedTable(el, {
          key: sec.key,
          caption: sec.title,
          columns: sec.columns,
          rows: sec.rows,
          emptyText: "None.",
          rerender: renderDiff,
        });
      });
    }

    function renderAll() {
      if (state.view === "findings") {
        renderFindings();
      } else if (state.view === "eval") {
        renderEval();
      } else {
        renderDiff();
      }
    }

    setView("findings");
  }

  return {
    KIND_KEYS: KIND_KEYS,
    ViewerError: ViewerError,
    detectKind: detectKind,
    validateDocument: validateDocument,
    decodeBytes: decodeBytes,
    parseDocument: parseDocument,
    distinctValues: distinctValues,
    severityOptions: severityOptions,
    filterFindings: filterFindings,
    paginate: paginate,
    formatMetric: formatMetric,
    barFraction: barFraction,
    canonicalJson: canonicalJson,
    pairChanges: pairChanges,
    shortValue: shortValue,
    evalRows: evalRows,
    countBy: countBy,
    startViewer: startViewer,
  };
});
