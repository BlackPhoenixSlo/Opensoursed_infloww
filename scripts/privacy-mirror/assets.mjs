import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { cssNormalize, cssTokens } from "./css.mjs";
import { fontFaces } from "./icons.mjs";

const MAX_ASSET_BYTES = 2 * 1024 * 1024;
const RASTER = /\.(?:png|jpe?g|gif|webp|avif|bmp|ico|apng)$/i;
const FONT_FILE = /\.(?:woff2?|ttf|otf|eot)$/i;
const SAFE_SEG = /^[\w-][\w.-]*$/;
const URL_FUNCS = new Set(["url", "src", "image-set", "-webkit-image-set"]);
const SVG_NS = "http://www.w3.org/2000/svg";

const nameOf = (buf) => [...crypto.createHash("sha256").update(buf).digest("hex").slice(0, 12)].map((c) => "abcdefghijklmnop"[parseInt(c, 16)]).join("");
const decode = (s) => {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
};

function importsOf(tokens, text) {
  const out = [];
  let depth = 0;
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i];
    if (t.type === "{") depth++;
    else if (t.type === "}") depth = Math.max(0, depth - 1);
    if (depth || t.type !== "at" || t.value.toLowerCase() !== "import") continue;
    let j = i + 1;
    let nest = 0;
    for (; j < tokens.length; j++) {
      const k = tokens[j].type;
      if (k === "function" || k === "(") nest++;
      else if (k === ")") nest--;
      else if (!nest && (k === ";" || k === "{")) break;
    }
    const body = tokens.slice(i + 1, j).filter((x) => x.type !== "ws" && x.type !== "comment");
    const end = tokens[j]?.type === ";" ? tokens[j].end : (tokens[j]?.start ?? text.length);
    let ref = null;
    let rest = body.length;
    if (body[0]?.type === "url" || body[0]?.type === "string") [ref, rest] = [body[0].value, 1];
    else if (body[0]?.type === "function" && body[0].value.toLowerCase() === "url" && body[1]?.type === "string" && body[2]?.type === ")") [ref, rest] = [body[1].value, 3];
    const from = body[rest]?.start ?? end;
    if (body.slice(rest).some((x) => x.type === "url" || (x.type === "function" && URL_FUNCS.has(x.value.toLowerCase())))) ref = null;
    out.push({ start: t.start, end, ref, cond: text.slice(from, tokens[j]?.type === ";" ? tokens[j].start : end).trim() });
    i = j;
  }
  return out;
}

function importParts(cond) {
  let rest = cond;
  let layer = null;
  let supports = null;
  const lead = rest.match(/^layer(?:\(([^()]*)\))?(?![\w-])\s*/i);
  if (lead) [layer, rest] = [lead[1]?.trim() ?? "", rest.slice(lead[0].length)];
  const sup = rest.match(/^supports\(/i);
  if (sup) {
    let nest = 0;
    let k = sup[0].length - 1;
    for (; k < rest.length; k++) if (rest[k] === "(") nest++;
    else if (rest[k] === ")" && --nest === 0) break;
    [supports, rest] = [`(${rest.slice(sup[0].length, k)})`, rest.slice(k + 1).trim()];
  }
  return { layer, supports, media: rest };
}

function wrapImport(css, cond) {
  const { layer, supports, media: rest } = importParts(cond);
  let out = css.replace(/^\s*@charset\s*"[^"]*"\s*;/i, "");
  if (rest) out = `@media ${rest}{${out}}`;
  if (supports) out = `@supports ${supports}{${out}}`;
  if (layer !== null) out = `@layer${layer ? ` ${layer}` : ""}{${out}}`;
  return out;
}

export function rewriteCss(raw, resolve, imp = () => "") {
  const text = cssNormalize(raw);
  const { tokens } = cssTokens(text);
  const imports = importsOf(tokens, text);
  const edits = imports.map(({ start, end, ref, cond }) => [start, end, ref === null ? "" : imp(ref, cond)]);
  const inImport = (t) => imports.some((m) => t.start >= m.start && t.end <= m.end);
  const stack = [];
  for (const t of tokens) {
    if (t.type === "function") stack.push(t.value.toLowerCase());
    else if (t.type === "(" || t.type === "[") stack.push("(");
    else if (t.type === ")" || t.type === "]") stack.pop();
    else if ((t.type === "url" || (t.type === "string" && URL_FUNCS.has(stack.at(-1)))) && !inImport(t)) {
      const v = resolve(t.value);
      if (v !== null) edits.push([t.start, t.end, t.type === "url" ? `url("${v}")` : `"${v}"`]);
    }
  }
  let out = text;
  for (const [start, end, fill] of edits.sort((a, b) => a[0] - b[0]).reverse()) out = out.slice(0, start) + fill + out.slice(end);
  return out;
}

export function makeAssets({ capture, list, stage, build, staticUrl, blank, needles, noteAsset, scrubCss, parseSvg, scrubSvg }) {
  const keyOf = (u) => `${u.origin}${u.pathname}`;
  const byUrl = new Map();
  const rank = new Map();
  for (const a of Array.isArray(list) ? list : []) {
    let u;
    try {
      u = new URL(a?.url);
    } catch {
      continue;
    }
    const file = typeof a.file === "string" ? path.resolve(capture, a.file) : null;
    const r = u.searchParams.get("v") === build ? 2 : u.search ? 0 : 1;
    if (!file?.startsWith(capture + path.sep) || r < (rank.get(keyOf(u)) ?? 0)) continue;
    byUrl.set(keyOf(u), file);
    rank.set(keyOf(u), r);
  }
  const stats = { copied: 0, bytes: 0, blanked: [], css: [], faces: [] };
  const trackFaces = (text) => {
    for (const f of fontFaces(text)) stats.faces.push({ family: f.family, key: f.urls.join(" "), urls: f.urls.length });
  };
  const loaded = new Map();
  const written = new Set();
  const write = (dir, ext, buf) => {
    const rel = `${dir}${nameOf(buf)}.${ext}`;
    if (!written.has(rel)) {
      written.add(rel);
      const dest = path.join(stage, "static", build, ...rel.split("/"));
      fs.mkdirSync(path.dirname(dest), { recursive: true });
      fs.writeFileSync(dest, buf);
      stats.copied++;
      stats.bytes += buf.length;
      noteAsset(`${staticUrl}/${build}/${rel}`);
    }
    return `${staticUrl}/${build}/${rel}`;
  };
  const blanked = (why, where, shown) => {
    stats.blanked.push(`blanked asset ref (${why}) in ${where}: ${shown}`);
    return blank;
  };

  const body = (ext, buf, base, where) => {
    if (ext === "css") {
      const text = buf.toString("utf8");
      const css = scrubCss(rewriteCss(text, (v) => resolve(v, base, where), inline(base, where)));
      if (css !== null) {
        stats.css.push(css);
        trackFaces(text);
      }
      return css === null ? null : Buffer.from(css);
    }
    if (ext === "svg") {
      const dom = parseSvg(buf.toString("utf8"));
      if (!dom) return null;
      rewriteDoc(dom.window.document, base, where);
      const svg = scrubSvg(dom);
      return svg === null ? null : Buffer.from(svg);
    }
    return null;
  };

  function inline(base, where) {
    return (ref, cond) => {
      const got = load(ref, base, where, "css");
      return got?.ext === "css" ? wrapImport(got.out.toString("utf8"), cond) : "";
    };
  }

  function resolve(ref, base, where, as) {
    const got = load(ref, base, where, as);
    return got === null || typeof got === "string" ? got : write(got.dir, got.ext, got.out);
  }

  function load(ref, base, where, as) {
    const v = ref.trim();
    if (!v || v.startsWith("#")) return null;
    if (/^data:/i.test(v)) {
      const m = v.match(/^data:([^,;]*)((?:;[^,;]*)*),([\s\S]*)$/i);
      if (!m || m[1].trim().toLowerCase() !== "image/svg+xml") return blank;
      const buf = /;base64/i.test(m[2]) ? Buffer.from(m[3], "base64") : Buffer.from(decode(m[3]), "utf8");
      if (buf.length > MAX_ASSET_BYTES) return blanked("too large", where, "a data: URI");
      const out = body("svg", buf, base, `a data: file from ${where}`);
      return out ? { dir: "data/", ext: "svg", out } : blanked("unusable", where, "a data: URI");
    }
    let u;
    try {
      u = new URL(v, base);
    } catch {
      return blank;
    }
    if (!/^https?:$/.test(u.protocol) || RASTER.test(u.pathname) || FONT_FILE.test(u.pathname)) return blank;
    const key = keyOf(u);
    if (loaded.has(key)) return loaded.get(key) ?? blank;
    loaded.set(key, null);
    const segs = u.pathname.split("/").filter(Boolean);
    const lower = u.pathname.toLowerCase();
    const safe = segs.length > 0 && segs.every((s) => SAFE_SEG.test(s)) && !/\d{6,}/.test(lower) && !needles.some((n) => lower.includes(n));
    const shown = safe ? u.pathname : "a withheld ref";
    const file = byUrl.get(key);
    const stat = file ? fs.statSync(file, { throwIfNoEntry: false }) : null;
    if (!stat?.isFile()) return blanked("missing", where, shown);
    if (stat.size > MAX_ASSET_BYTES) return blanked("too large", where, shown);
    const ext = as ?? path.extname(u.pathname).slice(1).toLowerCase();
    const out = body(ext, fs.readFileSync(file), u.href, `asset ${shown}`);
    loaded.set(key, out ? { dir: "", ext, out } : blanked("unusable", where, shown));
    return loaded.get(key);
  }

  function rewriteDoc(doc, base, where) {
    const css = (v, imp = inline(base, where)) => rewriteCss(v, (r) => resolve(r, base, where), imp);
    for (const l of [...doc.querySelectorAll("link")]) {
      if (!/(?:^|\s)stylesheet(?:\s|$)/i.test(l.getAttribute("rel") || "") || !l.getAttribute("href")) continue;
      const v = resolve(l.getAttribute("href"), base, where, "css");
      if (!v?.endsWith(".css")) {
        l.remove();
        continue;
      }
      for (const a of [...l.attributes]) l.removeAttribute(a.name);
      l.setAttribute("rel", "stylesheet");
      l.setAttribute("href", v);
    }
    const media = [...doc.querySelectorAll("img[src]")].map((el) => [el, "src"]);
    for (const el of doc.getElementsByTagNameNS(SVG_NS, "image")) for (const n of ["href", "xlink:href"]) if (el.hasAttribute(n)) media.push([el, n]);
    for (const [el, n] of media) {
      const v = resolve(el.getAttribute(n), base, where);
      if (v !== null) el.setAttribute(n, v);
    }
    for (const el of doc.querySelectorAll("[style]")) el.setAttribute("style", css(el.getAttribute("style")));
    const hoist = (el) => (ref, cond) => {
      if (cond) return inline(base, where)(ref, cond);
      const v = resolve(ref, base, where, "css");
      if (v?.endsWith(".css")) {
        const l = doc.createElement("link");
        l.setAttribute("rel", "stylesheet");
        l.setAttribute("href", v);
        el.before(l);
      }
      return "";
    };
    for (const el of doc.querySelectorAll("style")) {
      const raw = el.textContent;
      el.textContent = css(raw, doc.contentType === "text/html" ? hoist(el) : undefined);
      trackFaces(raw);
    }
  }

  return { rewriteDoc, stats };
}
