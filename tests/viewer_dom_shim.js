// A small, dependency-free DOM for testing viewer/app.js under Node.
//
// It implements only what the viewer uses: elements, text nodes, attributes,
// `hidden`, `disabled`, `value` (inputs, selects, options), classList,
// events with bubbling, focus, and getElementById. `parseHtml` builds a
// document from viewer/index.html with a minimal parser for that page.
//
// Any HTML-parsing setter (innerHTML, outerHTML, insertAdjacentHTML) throws,
// so a test fails if the viewer ever tries to write markup.
"use strict";

const VOID_TAGS = new Set(["meta", "link", "input", "br", "img", "hr"]);
const HTML_NS = "http://www.w3.org/1999/xhtml"; // XML namespace name, not a request

class Node {
  constructor(ownerDocument) {
    this.ownerDocument = ownerDocument;
    this.parentNode = null;
    this.childNodes = [];
    this._listeners = new Map();
  }

  appendChild(child) {
    if (child.parentNode) {
      child.parentNode.removeChild(child);
    }
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }

  removeChild(child) {
    const i = this.childNodes.indexOf(child);
    if (i === -1) {
      throw new Error("not a child");
    }
    this.childNodes.splice(i, 1);
    child.parentNode = null;
    return child;
  }

  replaceChildren(...nodes) {
    for (const c of this.childNodes) {
      c.parentNode = null;
    }
    this.childNodes = [];
    for (const n of nodes) {
      this.appendChild(typeof n === "string" ? this.ownerDocument.createTextNode(n) : n);
    }
  }

  contains(node) {
    for (let n = node; n; n = n.parentNode) {
      if (n === this) {
        return true;
      }
    }
    return false;
  }

  get textContent() {
    return this.childNodes.map((c) => c.textContent).join("");
  }

  set textContent(text) {
    this.replaceChildren();
    if (text !== "") {
      this.appendChild(this.ownerDocument.createTextNode(String(text)));
    }
  }

  addEventListener(type, fn) {
    if (!this._listeners.has(type)) {
      this._listeners.set(type, []);
    }
    this._listeners.get(type).push(fn);
  }

  dispatchEvent(event) {
    event.target = event.target || this;
    for (let n = this; n; n = n.parentNode) {
      event.currentTarget = n;
      for (const fn of (n._listeners.get(event.type) || []).slice()) {
        fn.call(n, event);
      }
      if (!event.bubbles) {
        break;
      }
    }
    return !event.defaultPrevented;
  }
}

class Text extends Node {
  constructor(ownerDocument, data) {
    super(ownerDocument);
    this.nodeType = 3;
    this.data = data;
  }

  get textContent() {
    return this.data;
  }

  set textContent(text) {
    this.data = String(text);
  }
}

function refuseHtml() {
  throw new Error("HTML-parsing APIs must not be used by the viewer");
}

class Element extends Node {
  constructor(ownerDocument, tagName, namespaceURI) {
    super(ownerDocument);
    this.nodeType = 1;
    this.tagName = tagName;
    this.namespaceURI = namespaceURI;
    this.attributes = new Map();
    this._value = null;
    this._selected = undefined;
    const el = this;
    this.classList = {
      contains: (c) => el._classes().includes(c),
      add: (c) => {
        if (!el._classes().includes(c)) {
          el.setAttribute("class", el._classes().concat([c]).join(" "));
        }
      },
      remove: (c) => el.setAttribute("class", el._classes().filter((x) => x !== c).join(" ")),
    };
  }

  _classes() {
    return (this.getAttribute("class") || "").split(/\s+/).filter(Boolean);
  }

  setAttribute(name, value) {
    this.attributes.set(String(name), String(value));
  }

  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }

  hasAttribute(name) {
    return this.attributes.has(name);
  }

  removeAttribute(name) {
    this.attributes.delete(name);
  }

  get id() {
    return this.getAttribute("id") || "";
  }

  get children() {
    return this.childNodes.filter((c) => c instanceof Element);
  }

  get hidden() {
    return this.hasAttribute("hidden");
  }

  set hidden(v) {
    if (v) {
      this.setAttribute("hidden", "");
    } else {
      this.removeAttribute("hidden");
    }
  }

  get disabled() {
    return this.hasAttribute("disabled");
  }

  get value() {
    if (this.tagName === "select") {
      const opt = this._selectedOption();
      return opt ? opt.value : "";
    }
    if (this.tagName === "option") {
      return this.hasAttribute("value") ? this.getAttribute("value") : this.textContent;
    }
    return this._value !== null ? this._value : this.getAttribute("value") || "";
  }

  set value(v) {
    const text = String(v);
    if (this.tagName === "select") {
      const match = this.options.find((o) => o.value === text);
      for (const o of this.options) {
        o._selected = o === match;
      }
      return;
    }
    this._value = text;
  }

  get options() {
    return findAll(this, (n) => n.tagName === "option");
  }

  /**
   * The selected option: the one chosen by setting `value`, or none if
   * `value` was set to a value no option has; otherwise (options not yet
   * touched) the last option with a `selected` attribute, else the first.
   */
  _selectedOption() {
    const opts = this.options;
    if (opts.length && opts.every((o) => o._selected !== undefined)) {
      return opts.find((o) => o._selected) || null;
    }
    const marked = opts.filter((o) => o.hasAttribute("selected"));
    return marked.length ? marked[marked.length - 1] : opts[0] || null;
  }

  focus() {
    this.ownerDocument.activeElement = this;
  }

  click() {
    if (this.disabled) {
      return;
    }
    this.dispatchEvent(new Event("click", { bubbles: true }));
  }

  set innerHTML(_v) {
    refuseHtml();
  }

  get innerHTML() {
    return refuseHtml();
  }

  set outerHTML(_v) {
    refuseHtml();
  }

  insertAdjacentHTML() {
    refuseHtml();
  }
}

class Event {
  constructor(type, init) {
    this.type = type;
    this.bubbles = Boolean(init && init.bubbles);
    this.defaultPrevented = false;
    this.target = null;
    Object.assign(this, init || {});
  }

  preventDefault() {
    this.defaultPrevented = true;
  }
}

class Document extends Node {
  constructor() {
    super(null);
    this.ownerDocument = this;
    this.readyState = "complete";
    this.activeElement = null;
  }

  createElement(tag) {
    return new Element(this, String(tag).toLowerCase(), HTML_NS);
  }

  createElementNS(ns, tag) {
    return new Element(this, String(tag), ns);
  }

  createTextNode(text) {
    return new Text(this, String(text));
  }

  getElementById(id) {
    return findAll(this, (n) => n.id === id)[0] || null;
  }

  get body() {
    return findAll(this, (n) => n.tagName === "body")[0] || null;
  }
}

/** All element descendants of `root` (document order) matching `pred`. */
function findAll(root, pred) {
  const out = [];
  (function walk(node) {
    for (const c of node.childNodes) {
      if (c instanceof Element) {
        if (pred(c)) {
          out.push(c);
        }
        walk(c);
      }
    }
  })(root);
  return out;
}

const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" };

function decodeEntities(text) {
  return text.replace(/&(amp|lt|gt|quot|#39);/g, (_m, name) => ENTITIES[name]);
}

/**
 * Parse the viewer's own, well-formed index.html into a Document. This is
 * not a general HTML parser: it handles start/end tags, quoted and bare
 * attributes, void elements, comments, the doctype, and a few entities.
 * Script elements are kept but never executed.
 */
function parseHtml(html) {
  const doc = new Document();
  const stack = [doc];
  const token = /<!--[\s\S]*?-->|<!doctype[^>]*>|<\/([a-zA-Z0-9]+)\s*>|<([a-zA-Z0-9]+)((?:\s+[^\s=>]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*\/?>|([^<]+)/gi;
  const attrRe = /([^\s=>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  let m;
  while ((m = token.exec(html)) !== null) {
    const top = stack[stack.length - 1];
    if (m[1]) {
      const name = m[1].toLowerCase();
      while (stack.length > 1 && stack.pop().tagName !== name) {
        // close implicitly-closed elements
      }
    } else if (m[2]) {
      const el = doc.createElement(m[2]);
      let a;
      attrRe.lastIndex = 0;
      while ((a = attrRe.exec(m[3] || "")) !== null) {
        const v = a[2] !== undefined ? a[2] : a[3] !== undefined ? a[3] : a[4] !== undefined ? a[4] : "";
        el.setAttribute(a[1].toLowerCase(), decodeEntities(v));
      }
      top.appendChild(el);
      if (!VOID_TAGS.has(el.tagName)) {
        stack.push(el);
      }
    } else if (m[4]) {
      top.appendChild(doc.createTextNode(decodeEntities(m[4])));
    }
  }
  return doc;
}

module.exports = { Document, Element, Event, Text, findAll, parseHtml };
