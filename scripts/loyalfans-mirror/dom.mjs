import fs from "node:fs";
import { createRequire } from "node:module";

import { codePoint } from "./css.mjs";

const require = createRequire(new URL("../../app/package.json", import.meta.url));
const PARSE_ERROR = "http://www.mozilla.org/newlayout/xml/parsererror.xml";
const dropListener = () => {};
let host;
let parser;
let decoder;
let parse5;

function serializeDoc(doc) {
  return [...doc.childNodes].map((n) => (n.nodeType === 10 ? `<!DOCTYPE ${n.name}>` : n.nodeType === 8 ? `<!--${n.data}-->` : n.outerHTML ?? "")).join("");
}

function locate(doc, raw) {
  parse5 ??= createRequire(fs.realpathSync(require.resolve("jsdom")))("parse5");
  const found = new WeakMap();
  const pair = (node, twin) => {
    const nodes = [...node.childNodes].filter((n) => n.nodeType !== 3);
    const twins = twin.childNodes.filter((n) => n.nodeName !== "#text");
    if (nodes.length !== twins.length) throw new Error("the two parses differ");
    nodes.forEach((n, i) => {
      if (n.nodeType === 1 && n.localName !== twins[i].tagName) throw new Error("the two parses differ");
      found.set(n, twins[i].sourceCodeLocation);
      if (n.nodeType === 1) pair(n, twins[i]);
    });
  };
  pair(doc, parse5.parse(raw, { sourceCodeLocationInfo: true, scriptingEnabled: false }));
  return (n) => found.get(n);
}

export function parse(raw, { xml = false, locations = false } = {}) {
  if (!host) {
    const { JSDOM, VirtualConsole } = require("jsdom");
    host = new JSDOM("", { virtualConsole: new VirtualConsole() });
    host.window.addEventListener = dropListener;
    parser = new host.window.DOMParser();
  }
  const doc = parser.parseFromString(raw, xml ? "image/svg+xml" : "text/html");
  if (xml && doc.documentElement?.namespaceURI === PARSE_ERROR) throw new Error("not well-formed");
  return {
    window: { document: doc },
    nodeLocation: locations ? locate(doc, raw) : undefined,
    serialize: () => (xml ? new host.window.XMLSerializer().serializeToString(doc) : serializeDoc(doc)),
  };
}

const char = (hex) => codePoint(parseInt(hex, 16));
const percent = (v) =>
  v.replace(/(?:%[\da-f]{2})+/gi, (run) => {
    try {
      return decodeURIComponent(run);
    } catch {
      return run.replace(/%([0-7][\da-f])/gi, (_, hex) => char(hex));
    }
  });
const entities = (v) => {
  if (!/&(?:#|[a-z])/i.test(v)) return v;
  decoder ??= parse("").window.document.createElement("textarea");
  decoder.innerHTML = `.${v.replaceAll("<", "&lt;")}`;
  return decoder.textContent.slice(1);
};
const jsEscapes = (v) => v.replace(/\\u\{([\da-f]{1,6})\}|\\u([\da-f]{4})|\\x([\da-f]{2})|\\[nrt]/gi, (_, a, b, c) => (a || b || c ? char(a || b || c) : " "));
const cssEscapes = (v) => v.replace(/\\(?:([\da-f]{1,6})[ \t\n\r\f]?|(\r\n|[\n\r\f])|([\s\S]))/gi, (_, hex, nl, ch) => (hex ? char(hex) : nl ? "" : ch));
const compatible = (v) => v.normalize("NFKC");
const invisible = (v) => v.replace(/[\p{Cf}\p{Default_Ignorable_Code_Point}]/gu, "");
const DECODERS = [percent, entities, jsEscapes, cssEscapes, compatible, invisible];
const MAX_ROUNDS = 8;

export function forms(value) {
  const all = new Set([value]);
  let v = value;
  for (let round = 0; round < MAX_ROUNDS; round++) {
    const before = v;
    for (const decode of DECODERS) all.add((v = decode(v)));
    if (v === before) return { all: [...all], settled: true };
  }
  return { all: [...all], settled: false };
}
