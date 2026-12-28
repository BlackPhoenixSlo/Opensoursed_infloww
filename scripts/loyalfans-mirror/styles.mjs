import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { cssNormalize, cssTokens } from "./css.mjs";
import { isFixedToken, isPlainDecl, licensedFamilies } from "./fixed.mjs";
import { isLicensed, rebuildFont } from "./fonts.mjs";
import { drawIcon } from "./icons.mjs";
import { STATIC_URL, textKinds } from "./kinds.mjs";
import { cssKinds } from "./markup-policy.mjs";

const FONT_FILE = /\.(?:woff2?|ttf|otf|eot)$/i;
const URL_FUNCS = new Set(["url", "src", "image-set", "-webkit-image-set"]);
const FONT_VAR = /^--.*(?:font|family)/;
const ICON_TEXT = /^[\u{e000}-\u{f8ff}\u{f0000}-\u{10ffff}]+$/u;
const DARK_CLASS = {
  darkMode: ":is([data-theme=dark] :where(body),.oi-dark :where(body),.darkMode)",
  dark: ":is([data-theme=dark],.oi-dark,.dark)",
};

export const letters = (data) => [...crypto.createHash("sha256").update(data).digest("hex").slice(0, 12)].map((c) => "abcdefghijklmnop"[parseInt(c, 16)]).join("");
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
    out.push({ start: t.start, end, ref, media: text.slice(from, tokens[j]?.type === ";" ? tokens[j].start : end).trim() });
    i = j;
  }
  return out;
}

const apply = (text, edits) => {
  let out = text;
  for (const [start, end, fill] of edits.sort((a, b) => b[0] - a[0])) out = out.slice(0, start) + fill + out.slice(end);
  return out;
};

export function statements(text) {
  const out = [];
  let depth = 0;
  let nest = 0;
  let from = null;
  let open;
  for (const t of cssTokens(text).tokens) {
    if (from === null) {
      if (t.type === "ws" || t.type === ";") continue;
      [from, open] = [t.start, undefined];
    }
    if (t.type === "(" || t.type === "[" || t.type === "function") nest++;
    else if (t.type === ")" || t.type === "]") nest--;
    else if (nest) continue;
    else if (t.type === "{") {
      if (!depth++) open = t.start;
    } else if (t.type === "}" ? --depth === 0 : t.type === ";" && !depth) {
      out.push({ from, open, end: t.end });
      from = null;
    }
  }
  if (from !== null) out.push({ from, open: depth ? null : open, end: text.length });
  return out;
}

export function makeStyles({ capture, list, stage, build, blank, own, find, assets, scrubSvg }) {
  const files = new Map();
  for (const { url, file } of list) {
    const full = path.resolve(capture, file);
    if (!full.startsWith(capture + path.sep)) continue;
    files.set(url, full);
    const bare = url.split(/[?#]/)[0];
    if (!files.has(bare)) files.set(bare, full);
  }
  const known = { classes: new Set(), ids: new Set(), vars: new Set() };
  const stats = { files: 0, bytes: 0, dropped: 0, missing: 0, keptFonts: new Set(), droppedFonts: 0, drawn: new Set(), plain: new Set(), dark: false };
  const ctx = { build, assets, own };

  const write = (ext, data) => {
    const name = `${letters(data)}.${ext}`;
    const url = `${STATIC_URL}/${build}/${name}`;
    if (!assets.has(url)) {
      fs.writeFileSync(path.join(stage, "static", build, name), data);
      assets.add(url);
      stats.files++;
      stats.bytes += data.length;
    }
    return url;
  };

  const renamed = new Map();
  const rename = (v) => {
    if (!renamed.has(v)) {
      const kinds = new Set();
      textKinds(v, kinds, { own });
      renamed.set(v, kinds.size || find(v).length ? `${v.startsWith("--") ? "--" : ""}oi-${letters(v)}` : v);
    }
    return renamed.get(v);
  };
  const renameVars = (v) => v.replace(/(?<![\w-])--[\w-]+/g, (name) => (known.vars.has(name) ? rename(name) : "--"));

  const fileOf = (ref, base) => {
    let u;
    try {
      u = new URL(ref, base);
    } catch {
      return null;
    }
    const file = files.get(u.href.split("#")[0]) ?? files.get(`${u.origin}${u.pathname}`);
    return file && fs.statSync(file, { throwIfNoEntry: false })?.isFile() ? { url: u, data: fs.readFileSync(file) } : null;
  };

  const loaded = new Map();
  function svgUrl(key, read, where) {
    if (!loaded.has(key)) {
      const data = read();
      const out = data && scrubSvg(data.toString("utf8"), where);
      loaded.set(key, out ? write("svg", Buffer.from(out)) : blank);
    }
    return loaded.get(key);
  }

  function resolve(ref, base) {
    const v = ref.trim();
    if (!v || v.startsWith("#") || assets.has(v)) return null;
    const inline = v.match(/^data:image\/svg\+xml((?:;[^,;]*)*),([\s\S]*)$/i);
    if (inline) return svgUrl(v, () => Buffer.from(/;base64/i.test(inline[1]) ? Buffer.from(inline[2], "base64") : decode(inline[2])), "a data: address");
    let u;
    try {
      u = new URL(v, base);
    } catch {
      return blank;
    }
    if (FONT_FILE.test(u.pathname)) return null;
    return /\.svg$/i.test(u.pathname) ? svgUrl(u.href.split("#")[0], () => fileOf(v, base)?.data, "a site file") : blank;
  }

  function font(ref, base, family) {
    if (assets.has(ref)) return `url("${ref}") format("${ref.endsWith(".ttf") ? "truetype" : "woff2"}")`;
    const got = fileOf(ref, base);
    const made = got && rebuildFont(got.data, family);
    return made && `url("${write(made.ext, made.data)}") format("${made.format}")`;
  }

  function face(text, block, base) {
    const valueOf = (prop) => block.decls.find((d) => d.prop === prop)?.toks ?? [];
    const family = valueOf("font-family").filter((t) => t.type === "string" || t.type === "ident").map((t) => t.value).join(" ");
    const refs = valueOf("src").filter((t, i, all) => t.type === "url" || (t.type === "string" && all[i - 1]?.value === "url")).map((t) => t.value);
    const src = isLicensed(family) ? refs.map((r) => font(r, base, family)).filter(Boolean) : [];
    if (!src.length) {
      stats.droppedFonts++;
      return "";
    }
    stats.keptFonts.add(family);
    const rest = block.decls.filter((d) => d.prop && d.prop !== "src").map((d) => text.slice(d.start, d.end));
    return `@font-face{${[...rest, `src:${src.join(",")}`].join(";")}}`;
  }

  function iconRule(selector) {
    const name = selector.findLast((c) => c.startsWith("lf-")) ?? selector.at(-1) ?? "";
    const { svg, drawn } = drawIcon(name.replace(/^lf-/, ""));
    stats[drawn ? "drawn" : "plain"].add(name);
    const mask = `url("${write("svg", Buffer.from(svg))}") center/contain no-repeat`;
    return `content:"";display:inline-block;width:1em;height:1em;background-color:currentColor;-webkit-mask:${mask};mask:${mask}`;
  }

  const isVar = (t) => t.value.startsWith("--");

  function editSheet(text, base) {
    const edits = [];
    const stack = [];
    let seg = [];
    let nest = 0;
    const cut = (start, end, fill) => {
      for (let i = edits.length - 1; i >= 0; i--) if (edits[i][0] >= start && edits[i][1] <= end) edits.splice(i, 1);
      edits.push([start, end, fill]);
    };
    const swap = (t) => {
      const v = rename(t.value);
      if (v !== t.value) edits.push([t.type === "hash" ? t.start + 1 : t.start, t.end, v]);
    };
    const prelude = (toks) => {
      const classes = [];
      const at = toks.find((t) => t.type !== "ws");
      if (at?.type === "at") {
        toks.filter((t) => t.type === "ident" && (/keyframes$/i.test(at.value) || isVar(t))).forEach(swap);
        return { name: at.value.toLowerCase(), classes };
      }
      let bracket = 0;
      let key = "";
      let leaks = false;
      toks.forEach((t, i) => {
        if (t.type === "[") [bracket, key] = [bracket + 1, ""];
        else if (t.type === "]") bracket--;
        else if (bracket) {
          if (t.type !== "ident" && t.type !== "string") return;
          if (find(t.value).length && (key ? !isFixedToken(key, t.value) : t.value.startsWith("data-"))) leaks = true;
          key ||= t.value;
        } else if (t.type === "hash") {
          known.ids.add(t.value);
          swap(t);
        } else if (t.type === "ident" && toks[i - 1]?.value === ".") {
          known.classes.add(t.value);
          classes.push(t.value);
          if (Object.hasOwn(DARK_CLASS, t.value)) {
            stats.dark = true;
            edits.push([toks[i - 1].start, t.end, DARK_CLASS[t.value]]);
          } else swap(t);
        }
      });
      return { name: "", classes, leaks };
    };
    const decl = (all) => {
      const toks = all.filter((t) => t.type !== "ws");
      if (!toks.length) return;
      const prop = toks[0].type === "ident" && toks[1]?.type === ":" ? toks[0].value.toLowerCase() : "";
      const value = toks.slice(2);
      const [start, end] = [toks[0].start, toks.at(-1).end];
      const holder = stack.at(-1);
      holder?.decls.push({ prop, toks: value, start, end });
      const isLeak = (t) => (t.type === "string" || t.type === "hash" || (t.type === "ident" && !isVar(t))) && find(t.value).length > 0;
      if (prop.startsWith("--") && value.some(isLeak)) {
        stats.dropped++;
        cut(start, end, "");
        return;
      }
      toks.filter((t) => t.type === "ident" && (isVar(t) || (t !== toks[0] && /animation/.test(prop)))).forEach(swap);
      if (prop === "content") {
        const strings = value.filter((t) => t.type === "string" && t.value);
        if (strings.length && strings.every((t) => ICON_TEXT.test(t.value))) cut(start, end, iconRule(holder?.classes ?? []));
        else if (strings.length || value.some((t) => t.type === "function" || t.type === "url")) cut(start, end, 'content:""');
      } else if (prop.startsWith("--")) {
        for (const t of value) if (t.type === "string" && !ICON_TEXT.test(t.value) && (isLicensed(t.value) || FONT_VAR.test(prop))) edits.push([t.start, t.end, isLicensed(t.value) ? t.value.trim() : "sans-serif"]);
      } else if (prop === "quotes") cut(start, end, "quotes:none");
    };
    for (const t of cssTokens(text).tokens) {
      if (t.type === "ident" && isVar(t)) known.vars.add(t.value);
      if (t.type === "comment") edits.push([t.start, t.end, ""]);
      else if (!nest && (t.type === "{" || t.type === ";" || t.type === "}")) {
        if (t.type === "{") stack.push({ ...prelude(seg), start: seg.find((x) => x.type !== "ws")?.start ?? t.start, decls: [] });
        else decl(seg);
        const block = t.type === "}" && stack.pop();
        if (block && block.name === "font-face") cut(block.start, t.end, face(text, block, base));
        else if (block?.leaks) {
          stats.dropped++;
          cut(block.start, t.end, "");
        }
        seg = [];
      } else {
        if (t.type === "(" || t.type === "[" || t.type === "function") nest++;
        else if (t.type === ")" || t.type === "]") nest = Math.max(0, nest - 1);
        seg.push(t);
      }
    }
    decl(seg);
    return apply(text, edits);
  }

  const isDirty = (text, localRef) => {
    const kinds = new Set();
    cssKinds(text, { ...ctx, localRef }, kinds);
    return kinds.size > 0;
  };
  function prune(text, localRef) {
    if (!isDirty(text, localRef)) return text;
    return statements(text)
      .map(({ from, open, end }) => {
        const whole = text.slice(from, end);
        if (!isDirty(whole, localRef)) return whole;
        if (open === undefined || open === null || isDirty(`${text.slice(from, open)}{}`, localRef)) {
          stats.dropped++;
          return "";
        }
        return `${text.slice(from, open)}{${prune(text.slice(open + 1, end - 1), localRef)}}`;
      })
      .join("");
  }

  const sheets = new Map();
  function sheet(raw, base, chain = []) {
    const key = letters(`${base}\n${raw}`);
    if (sheets.has(key)) return sheets.get(key);
    const text = cssNormalize(raw).replace(/^\s*@charset\s*"[^"]*"\s*;/i, "");
    const { tokens } = cssTokens(text);
    const imports = importsOf(tokens, text);
    const edits = imports.map(({ start, end, ref, media }) => {
      const got = ref !== null && !/^(?:layer|supports)/i.test(media) ? fileOf(ref, base) : null;
      if (!got || chain.includes(got.url.href)) {
        stats.missing++;
        return [start, end, ""];
      }
      const css = sheet(got.data.toString("utf8"), got.url.href, [...chain, got.url.href]);
      return [start, end, media ? `@media ${media}{${css}}` : css];
    });
    const stack = [];
    for (const t of tokens) {
      if (t.type === "function") stack.push(t.value.toLowerCase());
      else if (t.type === "(" || t.type === "[") stack.push("(");
      else if (t.type === ")" || t.type === "]") stack.pop();
      else if ((t.type === "url" || (t.type === "string" && URL_FUNCS.has(stack.at(-1)))) && !imports.some((m) => t.start >= m.start && t.end <= m.end)) {
        const v = resolve(t.value, base);
        if (v !== null) edits.push([t.start, t.end, t.type === "url" ? `url("${v}")` : `"${v}"`]);
      }
    }
    const out = prune(editSheet(apply(text, edits), base));
    sheets.set(key, out);
    return out;
  }

  const links = new Map();
  function linked(href, base) {
    const key = `${base}\n${href}`;
    if (!links.has(key)) {
      const got = fileOf(href, base);
      links.set(key, got && write("css", Buffer.from(sheet(got.data.toString("utf8"), got.url.href, [got.url.href]))));
    }
    return links.get(key);
  }

  function inlineStyle(value, base, localRef) {
    const edits = [];
    const stack = [];
    const text = cssNormalize(value);
    for (const t of cssTokens(text).tokens) {
      if (t.type === "function") stack.push(t.value.toLowerCase());
      else if (t.type === "(") stack.push("(");
      else if (t.type === ")") stack.pop();
      else if (t.type === "url" || (t.type === "string" && URL_FUNCS.has(stack.at(-1)))) {
        const v = resolve(t.value, base);
        if (v !== null) edits.push([t.start, t.end, t.type === "url" ? `url("${v}")` : `"${v}"`]);
      } else if (t.type === "comment") edits.push([t.start, t.end, ""]);
    }
    const made = apply(text, edits);
    const kept = statements(made).map(({ from, end }) => made.slice(from, end).replace(/^(font-family\s*:)([^;]*)/i, (_, prop, families) => `${prop}${licensedFamilies(families)}`));
    return prune(kept.filter((d) => isPlainDecl(d, (name) => known.vars.has(name))).map(renameVars).join(""), localRef).trim();
  }

  return { sheet, linked, inlineStyle, imageUrl: (v, base) => resolve(v, base) ?? (assets.has(v) ? v : blank), rename, renameVars, known, stats };
}

