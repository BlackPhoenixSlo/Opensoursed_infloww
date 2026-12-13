import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { APP_ROOT as APP } from "@/test-import-graph";

// Non-subject :has() (group-has-*, peer-has-*, `X:has(..) Y`) makes Chrome restyle the whole document on every DOM change; subject :has() restyles only its own element.
function sources(): string[] {
  return ["app", "components", "contexts", "lib", "hooks", "plugins"].flatMap((dir) =>
    readdirSync(join(APP, dir), { recursive: true, encoding: "utf8" })
      .filter((f) => /\.(tsx?|jsx?|mjs|css)$/.test(f) && !/\.test\.tsx?$/.test(f) && !/node_modules|__fixtures__/.test(f))
      .map((f) => join(dir, f)));
}

const CLOSE: Record<string, string> = { "(": ")", "[": "]", "{": "}", '"': '"', "'": "'" };

function skip(s: string, i: number): number {
  if (s[i] === "\\") return Math.min(i + 2, s.length);
  const close = CLOSE[s[i]];
  if (!close) return i + 1;
  for (let j = i + 1; j < s.length;) {
    if (s[j] === close) return j + 1;
    j = close === '"' || close === "'" ? j + (s[j] === "\\" ? 2 : 1) : skip(s, j);
  }
  return s.length;
}

type Part = { text: string; at: number };

function splitTop(s: string, sep: RegExp): Part[] {
  const out: Part[] = [];
  let from = 0;
  for (let i = 0; i <= s.length;) {
    if (i === s.length || sep.test(s[i])) {
      const raw = s.slice(from, i), text = raw.trim();
      if (text) out.push({ text, at: from + raw.indexOf(text) });
      from = ++i;
    } else i = skip(s, i);
  }
  return out;
}

const COMBINATOR = /[\s>+~]/;
const HAS = /:has\(/i;
const hasOutsideAttr = (c: string) => HAS.test(c.replace(/\[(?:\\.|"[^"]*"|'[^']*'|[^\]"'\\])*\]/g, "[]"));
const compounds = (sel: string) => splitTop(sel, COMBINATOR).map((p) => p.text);

function topLevel(s: string, ch: string): boolean {
  for (let i = 0; i < s.length; i = skip(s, i)) if (s[i] === ch) return true;
  return false;
}

function pseudoArgs(compound: string): string[] {
  const out: string[] = [];
  for (let i = 0; i < compound.length;) {
    const m = compound[i] === ":" ? /^:+([\w-]+)\(/.exec(compound.slice(i)) : null;
    if (!m) { i = skip(compound, i); continue; }
    const open = i + m[0].length - 1, end = skip(compound, open);
    if (m[1].toLowerCase() !== "has") out.push(compound.slice(open + 1, end - 1));
    i = end;
  }
  return out;
}

function ancestorHas(sel: string): string | null {
  const cs = splitTop(sel, COMBINATOR);
  const k = cs.slice(0, -1).findIndex((c) => hasOutsideAttr(c.text));
  if (k >= 0) return sel.slice(0, cs[k].at + cs[k].text.length).trim();
  const subj = cs.at(-1)?.text ?? "";
  return pseudoArgs(subj).some((a) => splitTop(a, /,/).some((p) => ancestorHas(p.text))) ? sel : null;
}

function escapesAmp(sel: string): boolean {
  const cs = compounds(sel), subj = cs.at(-1) ?? "";
  return cs.slice(0, -1).some((c) => c.includes("&")) || !topLevel(subj, "&") || pseudoArgs(subj).some((a) => a.includes("&"));
}

type Found = { at: number; text: string };
type Scan = { hits: Found[]; seen: [number, number][] };

function statements(css: string): { prelude: Part; body: Part | null }[] {
  const out: { prelude: Part; body: Part | null }[] = [];
  const prelude = (from: number, to: number): Part => {
    const raw = css.slice(from, to), text = raw.trim();
    return { text, at: from + raw.indexOf(text) };
  };
  let from = 0;
  for (let i = 0; i <= css.length;) {
    if (i === css.length || css[i] === ";" || css[i] === "}") {
      const p = prelude(from, i);
      if (p.text) out.push({ prelude: p, body: null });
      from = ++i;
    } else if (css[i] === "{") {
      const end = skip(css, i);
      out.push({ prelude: prelude(from, i), body: { text: css.slice(i + 1, end - 1), at: i + 1 } });
      from = i = end;
    } else i = skip(css, i);
  }
  return out;
}

function walkCss(css: string, base: number, ctx: string | null, out: Scan) {
  const seen = (p: Part) => out.seen.push([base + p.at, base + p.at + p.text.length]);
  for (const { prelude, body } of statements(css)) {
    const p = prelude.text;
    if (p.startsWith("@")) {
      const name = (/^@[\w-]+/.exec(p)?.[0] ?? "@").toLowerCase();
      if (name === "@apply") tailwind(p.slice(6), base + prelude.at + 6, out);
      else if (name === "@custom-variant" || name === "@variant") {
        const paren = /\(([\s\S]*)\)\s*$/.exec(p)?.[1] ?? "";
        if (splitTop(paren, /,/).some((s) => ancestorHas(s.text))) out.hits.push({ at: base + prelude.at, text: p });
        seen(prelude);
      } else if (name !== "@supports" && hasOutsideAttr(p)) { out.hits.push({ at: base + prelude.at, text: p }); seen(prelude); }
      else seen(prelude);
      if (body) walkCss(body.text, base + body.at, ctx, out);
      continue;
    }
    if (!body) continue;
    let next: string | null = null;
    for (const s of splitTop(p, /,/)) {
      const at = base + prelude.at + s.at;
      const anc = ancestorHas(s.text);
      if (anc) out.hits.push({ at, text: anc });
      else if (ctx && escapesAmp(s.text)) out.hits.push({ at, text: `${ctx} { ${s.text}` });
      else next ??= ctx ?? (HAS.test(compounds(s.text).at(-1) ?? "") ? s.text : null);
      out.seen.push([at, at + s.text.length]);
    }
    walkCss(body.text, base + body.at, next, out);
  }
}

function variants(token: string): Part[] {
  const parts: Part[] = [];
  let depth = 0, from = 0;
  for (let i = 0; i < token.length; i++) {
    const c = token[i];
    if (c === "\\") i++;
    else if (depth > 0 && (c === '"' || c === "'")) i = skip(token, i) - 1;
    else if (c === "[" || c === "(") depth++;
    else if (c === "]" || c === ")") depth = Math.max(0, depth - 1);
    else if (c === ":" && depth === 0) { parts.push({ text: token.slice(from, i), at: from }); from = i + 1; }
  }
  return parts;
}

const arbitrary = (v: string) => v.slice(1, -1).replace(/(?<!\\)_/g, " ");
const KNOWN = /^(?:(?:(?:group|peer|in)-)?(?:not-)?has-|(?:group|peer|in)-\[|\[)/i;

function twHit(vs: string[]): boolean {
  if (vs.some((v) => /^(?:group|peer|in)-(?:not-)?has-/i.test(v) || (/^(?:group|peer|in)-\[/i.test(v) && HAS.test(v)))) return true;
  const sels = (v: string) => splitTop(arbitrary(v), /,/).map((p) => p.text);
  if (vs.some((v) => v.startsWith("[") && HAS.test(v) && sels(v).some((s) => ancestorHas(s)))) return true;
  const has = vs.findIndex((v) => /^(?:not-)?has-/i.test(v) || (v.startsWith("[") && HAS.test(v)));
  return has >= 0 && vs.slice(has + 1).some((v) =>
    v === "*" || v === "**" || (v.startsWith("[") && !v.startsWith("[@") && sels(v).some(escapesAmp)));
}

function tailwind(text: string, base: number, out: Scan) {
  for (const m of text.matchAll(/\S+/g)) {
    const at = base + m.index, vs = variants(m[0]);
    if (twHit(vs.map((v) => v.text))) out.hits.push({ at, text: m[0] });
    for (const v of vs) if (KNOWN.test(v.text)) out.seen.push([at + v.at, at + v.at + v.text.length]);
  }
}

function lexCss(src: string, base: number, out: Scan): string {
  let masked = "";
  for (let i = 0; i < src.length;) {
    if (src[i] === "/" && src[i + 1] === "*") {
      const e = src.indexOf("*/", i + 2), end = e < 0 ? src.length : e + 2;
      out.seen.push([base + i, base + end]);
      masked += src.slice(i, end).replace(/[^\n]/g, " ");
      i = end;
    } else {
      const end = src[i] === '"' || src[i] === "'" ? skip(src, i) : i + 1;
      masked += src.slice(i, end);
      i = end;
    }
  }
  return masked;
}

function lexJs(src: string, out: Scan): Part[] {
  const strings: Part[] = [];
  const code = (i: number, nested: boolean): number => {
    let depth = 0;
    while (i < src.length) {
      const c = src[i], d = src[i + 1];
      if (c === "/" && (d === "/" || d === "*") && !/[:\\]/.test(src[i - 1] ?? "")) {
        const e = src.indexOf(d === "/" ? "\n" : "*/", i + 2), end = e < 0 ? src.length : d === "/" ? e : e + 2;
        out.seen.push([i, end]);
        i = end;
      } else if (c === '"' || c === "'") {
        let j = i + 1;
        while (j < src.length && src[j] !== c && src[j] !== "\n") j += src[j] === "\\" ? 2 : 1;
        strings.push({ text: src.slice(i + 1, Math.min(j, src.length)), at: i + 1 });
        i = j + 1;
      } else if (c === "`") i = template(i + 1);
      else if (c === "{") { depth++; i++; }
      else if (c === "}" && nested && depth === 0) return i + 1;
      else { if (c === "}") depth--; i++; }
    }
    return i;
  };
  const template = (i: number): number => {
    const at = i;
    let text = "";
    while (i < src.length && src[i] !== "`") {
      if (src[i] === "\\") { text += src.slice(i, i + 2); i += 2; }
      else if (src[i] === "$" && src[i + 1] === "{") { const e = code(i + 2, true); text += " ".repeat(e - i); i = e; }
      else text += src[i++];
    }
    strings.push({ text, at });
    return i + 1;
  };
  code(0, false);
  return strings;
}

const OCCURRENCE = /:has\(|has-\[|(?:group|peer|in|not)-has-/gi;

function scan(file: string, src: string): { hits: Found[]; unread: Found[] } {
  const out: Scan = { hits: [], seen: [] };
  if (file.endsWith(".css")) walkCss(lexCss(src, 0, out), 0, null, out);
  else for (const s of lexJs(src, out)) {
    tailwind(s.text, s.at, out);
    if (s.text.includes("{")) walkCss(lexCss(s.text, s.at, out), s.at, null, out);
  }
  const unread = [...src.matchAll(OCCURRENCE)]
    .filter((m) => !out.seen.some(([a, b]) => m.index >= a && m.index < b))
    .map((m) => ({ at: m.index, text: m[0] }));
  return { hits: out.hits.sort((a, b) => a.at - b.at), unread };
}

const lineOf = (src: string, at: number) => src.slice(0, at).split("\n").length;

function nonSubjectHas(file: string, text: string): string[] {
  const { hits, unread } = scan(file, text);
  return [...hits.map((h) => h.text), ...unread.map((u) => `unread ${u.text} @${lineOf(text, u.at)}`)];
}

// Fixtures are split so Tailwind's source scan never sees a whole class and emits the rule this test bans.
const G = "group-", P = "peer-", H = "has-", HP = ":has(", HU = ":HAS(", I = "in-", N = "not-";

describe("non-subject :has() guard", () => {
  it.each([
    ["a.tsx", `cn("${G}${H}[[data-rows='2']]/hdr:self-center")`, [`${G}${H}[[data-rows='2']]/hdr:self-center`]],
    ["a.tsx", `"${P}${H}checked:opacity-40 flex"`, [`${P}${H}checked:opacity-40`]],
    ["a.tsx", `"sm:${G}${H}[:focus]:block"`, [`sm:${G}${H}[:focus]:block`]],
    ["a.tsx", `"[&${HP}textarea:focus)_.toolbar]:opacity-50"`, [`[&${HP}textarea:focus)_.toolbar]:opacity-50`]],
    ["a.tsx", `"${H}[:focus]:[&_.toolbar]:opacity-50"`, [`${H}[:focus]:[&_.toolbar]:opacity-50`]],
    ["a.tsx", `"${H}[:disabled]:opacity-40 ${G}data-[strip-rows='2']/hdr:mb-0"`, []],
    ["a.tsx", `"[&${HP}:not(.b))]:block"`, []],
    ["a.css", `.card:has(img) .title { color: red; }`, [".card:has(img)"]],
    ["a.css", `.row:has(> input) > span { color: red; }`, [".row:has(> input)"]],
    ["a.css", `.chat:has(textarea:focus) { & .toolbar { opacity: .5 } }`, [".chat:has(textarea:focus) { & .toolbar"]],
    ["a.css", `.chat:has(textarea:focus) { .toolbar { opacity: .5 } }`, [".chat:has(textarea:focus) { .toolbar"]],
    ["a.css", `.card:has(img):hover { color: red; }`, []],
    ["a.css", `.a:has(img)::after { content: ""; }`, []],
    ["a.css", `.a:has(:not(.b)) { color: red; }`, []],
    ["a.css", `.chat:has(textarea:focus) { &:hover { opacity: .5 } }`, []],
    ["a.css", `html:has([data-trial-banner]) { --trial-h: 48px; }`, []],
    ["a.css", `html:has([data-look="site"]),\nbody:has([data-look="site"]) {}`, []],
    ["a.tsx", `<style>{\`.chat${HP}textarea:focus) .toolbar { opacity: .5 }\`}</style>`, [".chat:has(textarea:focus)"]],
    ["a.tsx", `"${G}[${HP}textarea:focus)]:opacity-50"`, [`${G}[${HP}textarea:focus)]:opacity-50`]],
    ["a.tsx", `"${H}[:focus]:*:opacity-50 ${H}[:focus]:**:opacity-50"`, [`${H}[:focus]:*:opacity-50`, `${H}[:focus]:**:opacity-50`]],
    ["a.tsx", `"${I}${H}[:focus]:block ${I}${N}${H}[:focus]:block"`, [`${I}${H}[:focus]:block`, `${I}${N}${H}[:focus]:block`]],
    ["a.tsx", `"${G}${N}${H}[:focus]:block ${P}${N}${H}checked:block"`, [`${G}${N}${H}[:focus]:block`, `${P}${N}${H}checked:block`]],
    ["a.tsx", `"${H}[:focus]:[>.y]:block ${H}[:focus]:[_.y]:block"`, [`${H}[:focus]:[>.y]:block`, `${H}[:focus]:[_.y]:block`]],
    ["a.tsx", `<i className={'${G}${H}[x]:block'} />`, [`${G}${H}[x]:block`]],
    ["a.tsx", `// ${G}${H}[x]:block\n{/* ${P}${H}[x]:block */}\n<i />`, []],
    ["a.tsx", `"${H}[:focus]:[&.a\\_b]:block [&${HP}.a\\_b)]:block"`, []],
    ["a.tsx", `"${H}[:focus]:[&:is(.a_.b)]:block ${H}[:focus]:[&[data-a_b]]:block"`, []],
    ["a.css", `.chat:has(textarea:focus) { &:hover { opacity: 1 } & .toolbar { opacity: .5 } }`, [".chat:has(textarea:focus) { & .toolbar"]],
    ["a.css", `.chat:has(textarea:focus) { &:hover .y { opacity: .5 } }`, [".chat:has(textarea:focus) { &:hover .y"]],
    ["a.css", `.chat:has(textarea:focus) { &.on > .y { opacity: .5 } }`, [".chat:has(textarea:focus) { &.on > .y"]],
    ["a.css", `:is(:has(img), .x) .title { color: red; }`, [":is(:has(img), .x)"]],
    ["a.css", `.card:has(img)[aria-label="Product photo"] { color: red; }`, []],
    ["a.css", `.chat:has(textarea:focus) { @media (min-width: 640px) { opacity: .5 } @supports (display: grid) { opacity: 1 } @container (min-width: 1px) { &:hover { opacity: 1 } } }`, []],
    ["a.css", `:is(html:has(.x) .y) { color: red }`, [":is(html:has(.x) .y)"]],
    ["a.tsx", `"[&:is(html${HP}.x)_&)]:block"`, [`[&:is(html${HP}.x)_&)]:block`]],
    ["a.tsx", `"${N}${H}[:focus]:*:opacity-50"`, [`${N}${H}[:focus]:*:opacity-50`]],
    ["a.tsx", `<div className='${G}${H}[:focus]:block' />`, [`${G}${H}[:focus]:block`]],
    ["a.tsx", `const c = ['${G}${H}[:focus]:block']`, [`${G}${H}[:focus]:block`]],
    ["a.css", `HTML:HAS(.x) .y { color: red }`, ["HTML:HAS(.x)"]],
    ["a.css", `@scope (html:has(.x)) { .y { color: red } }`, ["@scope (html:has(.x))"]],
    ["a.tsx", `<input accept="image/*" /><div className="${G}${H}[:focus]:block" />{/* end */}`, [`${G}${H}[:focus]:block`]],
    ["a.css", `.a { @apply flex } html:has(.x) .y { color: red; }`, ["html:has(.x)"]],
    ["a.css", `.a::before { content: "/*"; } html:has(.x) .y { color: red } /* end */`, ["html:has(.x)"]],
    ["a.css", `.a:has(.x) { :is(& .y) { opacity: .5 } }`, [".a:has(.x) { :is(& .y)"]],
    ["a.css", `.a:has(.x) { & .y & { opacity: .5 } }`, [".a:has(.x) { & .y &"]],
    ["a.tsx", `"${H}[:focus]:[&_.y,&]:block [&${HP}img),.b_.c]:block"`, [`${H}[:focus]:[&_.y,&]:block`]],
    ["a.tsx", `"[&${HP}:focus)]:*:opacity-50 [&${HP}:focus)]:[&_.y]:block"`, [`[&${HP}:focus)]:*:opacity-50`, `[&${HP}:focus)]:[&_.y]:block`]],
    ["a.tsx", `"[html${HP}[title='a)b'])_&]:block ${G}${H}[a\\]b]:block [html${HU}.x)_&]:block"`,
      [`[html${HP}[title='a)b'])_&]:block`, `${G}${H}[a\\]b]:block`, `[html${HU}.x)_&]:block`]],
    ["a.tsx", `<style>{\`.a:has(.y) .b { color: \${"}"} }\`}</style>`, [".a:has(.y)"]],
    ["a.css", `@custom-variant v (html:has(.x) &);\n[data-rule=":has(img)"] .title {}`, ["@custom-variant v (html:has(.x) &)"]],
    ["a.css", `.a { @apply ${G}${H}[x]:block }`, [`${G}${H}[x]:block`]],
    ["a.ts", `document.querySelector(".a:has(.b)")\nconst x = "${G}${H}"`, ["unread :has( @1", `unread ${G}${H} @2`]],
  ])("%s %s", (file, text, want) => {
    expect(nonSubjectHas(file, text)).toEqual(want);
  });

  it("app sources use no non-subject :has() and every :has() is one the scanner read", () => {
    const files = sources();
    expect(files.some((f) => f.startsWith("contexts"))).toBe(true);
    expect(files.some((f) => f.startsWith("plugins"))).toBe(true);
    const problems = files.flatMap((f) => {
      const src = readFileSync(join(APP, f), "utf8"), { hits, unread } = scan(f, src);
      return [
        ...hits.map((h) => `${f}:${lineOf(src, h.at)}: non-subject :has(): ${h.text}`),
        ...unread.map((u) => `${f}:${lineOf(src, u.at)}: the scanner cannot read this ${u.text}: write it plainly or teach the scanner`),
      ];
    });
    expect(problems).toEqual([]);
  });
});

const DESC_LAST_VARIANT = /\b(?:group|peer|in)-(?:not-)?(?:last|only|nth-last)(?:-[^\s"'`:]+)?(?:\/[^\s"'`:]+)?:/gi;

function descendantLastVariants(file: string, src: string): string[] {
  const out: string[] = [];
  const sc: Scan = { hits: [], seen: [] };
  const chunks = file.endsWith(".css") ? [{ text: src, at: 0 }] : lexJs(src, sc);
  for (const s of chunks) {
    for (const m of s.text.matchAll(DESC_LAST_VARIANT)) {
      out.push(`${file}:${lineOf(src, s.at + m.index)}: ${m[0]}`);
    }
  }
  return out;
}

const L = "last", O = "only", NL = "nth-last";

describe("non-subject :last-child guard", () => {
  it.each([
    ["a.tsx", `"${G}${L}/row:hidden"`, [`a.tsx:1: ${G}${L}/row:`]],
    ["a.tsx", `"${G}${O}:hidden ${P}${NL}-[2]:block ${I}${L}:opacity-0"`, [`a.tsx:1: ${G}${O}:`, `a.tsx:1: ${P}${NL}-[2]:`, `a.tsx:1: ${I}${L}:`]],
    ["a.tsx", `"${L}:border-b-0 ${L}:mr-0"`, []],
    ["a.tsx", `// ${G}${L}/row:hidden\n<div />`, []],
  ])("%s %s", (file, text, want) => {
    expect(descendantLastVariants(file, text)).toEqual(want);
  });

  it("app sources use no descendant :last-child/:only-child/:nth-last-* variants", () => {
    const problems = sources().flatMap((f) => descendantLastVariants(f, readFileSync(join(APP, f), "utf8")));
    expect(problems).toEqual([]);
  });
});
