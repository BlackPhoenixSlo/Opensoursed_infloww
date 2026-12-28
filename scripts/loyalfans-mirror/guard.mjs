import fs from "node:fs";

import { isFontName, readFont } from "./assets.mjs";
import { parse } from "./dom.mjs";
import { BUILD_ID, Found, STATIC_URL, hostKinds, supplied, textKinds } from "./kinds.mjs";
import { HTML_NS, SAFE_NAME, SVG_NS, attrKinds, attrTextKinds, cssKinds, elementKinds, isAsset, isInline, isStyle, safeTag, words } from "./markup-policy.mjs";
import { JOINT } from "./scrub.mjs";
import { entries } from "./tree.mjs";
import { isBoot } from "./wire.mjs";

const VOID = words("area base br col embed hr img input link meta source track wbr basefont bgsound frame keygen param");
const MANAGER = "/loyalfans-manager";
const TABLE_ROW = /^  ("(?:[^"\\]|\\.)*"): ("(?:[^"\\]|\\.)*"),$/;

const DOCTYPE = "<!DOCTYPE html>";

const ENTITY = /&(?!(?:amp|lt|gt|quot|nbsp);)/g;
const startTagOf = (el) => {
  const html = el.cloneNode(false).outerHTML;
  const close = `</${el.localName}>`;
  return el.namespaceURI === HTML_NS && VOID.has(el.localName) ? html : html.endsWith(close) ? html.slice(0, -close.length) : html;
};
const lineAt = (text, i) => `line ${text.slice(0, i).split("\n").length}`;

const stepOf = (el, i) => (i > 1 ? `${safeTag(el)}[${i}]` : safeTag(el));

export function elementPath(el) {
  const parts = [];
  for (let n = el; n?.nodeType === 1; n = n.parentNode) {
    let i = 1;
    for (let s = n.previousElementSibling; s; s = s.previousElementSibling) if (s.localName === n.localName) i++;
    parts.unshift(stepOf(n, i));
  }
  return `/${parts.join("/")}`;
}

function markupKinds(raw, ctx, xml = false) {
  const kinds = new Found();
  let dom;
  try {
    dom = parse(raw, xml ? { xml } : { locations: true });
  } catch {
    kinds.add("attribute");
    return kinds;
  }
  const doc = dom.window.document;
  const svgCtx = { ...ctx, localRef: (v) => /^#[A-Za-z_][\w-]*$/.test(v) && doc.getElementById(v.slice(1))?.namespaceURI === SVG_NS };
  const covered = new Uint8Array(raw.length + 1);
  const where = (n) => (xml ? null : dom.nodeLocation(n));
  const mark = (loc) => loc && covered.fill(1, loc.startOffset, loc.endOffset);
  const styles = [];
  const text = (v) => textKinds(v, kinds, { build: ctx.build, own: ctx.own });
  const runs = [];
  let run = null;
  const flush = () => {
    if (run) runs.push(run);
    run = null;
  };
  let boots = 0;
  const visit = (node, at = "document") => {
    const nth = new Map();
    for (const n of node.childNodes) {
      if (n.nodeType === n.ELEMENT_NODE) {
        nth.set(n.localName, (nth.get(n.localName) ?? 0) + 1);
        visitElement(n, `${at === "document" ? "" : at}/${stepOf(n, nth.get(n.localName))}`);
      }
      else if (n.nodeType === n.TEXT_NODE || n.nodeType === n.CDATA_SECTION_NODE) {
        if (!isStyle(node)) {
          kinds.within(at, () => text(n.data));
          run ??= { at, parts: [] };
          run.parts.push(n.data);
        }
      } else if (n.nodeType === n.COMMENT_NODE) {
        kinds.within(at, () => kinds.add("comment"));
        mark(where(n));
      } else if (n.nodeType === n.DOCUMENT_TYPE_NODE) mark(where(n));
      else kinds.within(at, () => kinds.add("dead-node"));
    }
  };
  const visitElement = (el, at) => {
    const ectx = el.namespaceURI === SVG_NS ? svgCtx : ctx;
    const inline = isInline(el);
    if (!inline) flush();
    kinds.within(at, () => {
      text(el.localName);
      if (!isBoot(el) || boots++) elementKinds(el, kinds, ectx);
      const loc = where(el);
      if (loc?.startTag) {
        mark(loc.startTag);
        if (raw.slice(loc.startTag.startOffset, loc.startTag.endOffset) !== startTagOf(el)) kinds.add("attribute");
      }
      if (loc?.endTag) {
        mark(loc.endTag);
        if (raw.slice(loc.endTag.startOffset, loc.endTag.endOffset) !== `</${el.localName}>`) kinds.add("attribute");
      }
      for (const { name, value } of el.attributes) {
        attrKinds(el, name, value, ectx, kinds);
        attrTextKinds(el, name, value, ectx, kinds);
      }
      if (isStyle(el)) {
        cssKinds(el.textContent, ectx, kinds);
        if (loc?.startTag) {
          const range = { startOffset: loc.startTag.endOffset, endOffset: loc.endTag?.startOffset ?? raw.length };
          mark(range);
          styles.push(range);
        }
      }
    });
    visit(el, at);
    if (!inline) flush();
  };
  visit(doc);
  flush();
  if (xml) {
    if (/<!DOCTYPE|<!ENTITY/i.test(raw)) kinds.add("entity");
    const decl = raw.match(/^<\?xml\b[^>]*?\bencoding\s*=\s*["']([^"']*)/i);
    if (decl && decl[1].toLowerCase() !== "utf-8") kinds.add("encoding");
  } else {
    if (!raw.startsWith(DOCTYPE)) kinds.within("doctype", () => kinds.add("dead-node"));
    for (const m of raw.matchAll(/<[a-zA-Z/!?]/g))
      if (!covered[m.index]) kinds.within(lineAt(raw, m.index), () => kinds.add("dead-node"));
  }
  const inStyle = (i) => styles.some((r) => i >= r.startOffset && i < r.endOffset);
  for (const m of raw.matchAll(ENTITY)) if (!inStyle(m.index)) kinds.within(lineAt(raw, m.index), () => kinds.add("entity"));
  for (const r of runs) if (r.parts.length > 1) kinds.within(r.at, () => {
    text(r.parts.join(JOINT));
    text(r.parts.join(" "));
  });
  return kinds;
}

function byLine(found, text, scanText) {
  const whole = new Set();
  scanText(text, whole);
  if (!whole.size) return;
  const seen = new Set();
  text.split("\n").forEach((line, i) => {
    const own = new Set();
    scanText(line, own);
    for (const k of own) {
      if (!whole.has(k)) continue;
      seen.add(k);
      found.within(`line ${i + 1}`, () => found.add(k));
    }
  });
  for (const k of whole) if (!seen.has(k)) found.add(k);
}

const textScan = (ctx) => (text, kinds) => textKinds(text, kinds, { build: ctx.build, own: ctx.own });

function cssFileKinds(raw, ctx) {
  const kinds = new Found();
  byLine(kinds, raw, (t, k) => cssKinds(t, ctx, k));
  return kinds;
}

function tableKinds(raw, ctx) {
  const kinds = new Found();
  const text = textScan(ctx);
  const rows = raw.split("\n").map((line) => {
    const m = line.match(TABLE_ROW);
    try {
      return m && [JSON.parse(m[1]), JSON.parse(m[2])];
    } catch {
      return null;
    }
  });
  const keys = new Set(rows.filter(Boolean).map(([k]) => k));
  const ok = (u) => u === "#" || u === MANAGER || (u.startsWith(`${MANAGER}/`) && keys.has(u.slice(MANAGER.length + 1))) || isAsset(u, ctx);
  rows.forEach((row, i) => {
    for (const v of row || [])
      kinds.within(`line ${i + 1}`, () => {
        text(v, kinds);
        for (const u of v.split(/\s+/)) if (/^[/\\#]/.test(u) && !ok(u)) kinds.add("sink");
      });
  });
  const rest = raw.split("\n").map((line, i) => (rows[i] ? "" : line));
  byLine(kinds, rest.join("\n"), text);
  return kinds;
}

export const isBadEncoding = (buf) => {
  const s = buf.toString("utf8");
  return s.charCodeAt(0) === 0xfeff || !Buffer.from(s, "utf8").equals(buf) || /[\0-\x08\x0b\x0c\x0e-\x1f\uffff]/.test(s);
};

const be16 = (buf) => Buffer.from(buf.subarray(0, buf.length & ~1)).swap16().toString("utf16le");
const binaryViews = (buf) => [buf.toString("latin1"), be16(buf), be16(buf.subarray(1))].map((v) => v.toLowerCase());

function fontKinds(font, ctx) {
  const kinds = new Found();
  const text = textScan(ctx);
  font.names.forEach((s, i) => kinds.within(`name record ${i + 1}`, () => text(s, kinds)));
  font.tables.forEach((t, i) =>
    kinds.within(`table ${i + 1}`, () => {
      for (const v of binaryViews(t)) {
        hostKinds(v, kinds);
        ctx.own(v, kinds);
      }
    }),
  );
  return kinds;
}

function fileKinds(entry, ctx, blankPng) {
  const kinds = new Found();
  const buf = fs.readFileSync(entry.full);
  const type = entry.name.match(/\.(html|svg|css)$/)?.[1];
  const built = ctx.build && entry.rel.startsWith(`static/${ctx.build}/`);
  if (type) {
    if (isBadEncoding(buf)) kinds.add("encoding");
    else {
      const raw = buf.toString("utf8");
      return type === "css" ? cssFileKinds(raw, ctx) : markupKinds(raw, ctx, type === "svg");
    }
  } else if (built && isFontName(entry.name)) {
    const font = readFont(entry.name, buf);
    if (font) return fontKinds(font, ctx);
    kinds.add("file-type");
  } else if (entry.rel !== "NOTICE.md" && !(built && entry.rel === `static/${ctx.build}/oi-blank.png` && buf.equals(blankPng))) kinds.add("file-type");
  return kinds;
}

export function guard(root, build, lib, blankPng, suppliedValues) {
  build = BUILD_ID.test(build ?? "") ? build : null;
  const tree = entries(root);
  const assets = new Set(tree.filter((e) => e.file && build && e.rel.startsWith(`static/${build}/`)).map((e) => `/loyalfans-mirror/${e.rel}`));
  const ctx = { build, assets, own: supplied(suppliedValues) };
  const leaks = new Set();
  const report = (where, found) => {
    for (const hit of found.hits) leaks.add(`${where}: ${hit}`);
  };
  for (const e of tree) {
    const kinds = new Found();
    kinds.within("path", () => {
      textScan(ctx)(`/loyalfans-mirror/${e.rel}`, kinds);
      if (!SAFE_NAME.test(e.name)) kinds.add("path-name");
    });
    if (!e.dir && !e.file) kinds.add("special-file");
    report(e.where, kinds);
    if (e.file) report(e.where, fileKinds(e, ctx, blankPng));
  }
  for (const { where, text } of lib) report(where, tableKinds(text, ctx));
  return [...leaks];
}
