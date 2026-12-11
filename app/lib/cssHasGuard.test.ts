import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { APP_ROOT as APP } from "@/test-import-graph";

// Non-subject :has() (group-has-*, peer-has-*, `X:has(..) Y`) makes Chrome restyle the whole document on every DOM change.
function sources(): string[] {
  return ["app", "components", "lib", "hooks"].flatMap((dir) =>
    readdirSync(join(APP, dir), { recursive: true, encoding: "utf8" })
      .filter((f) => /\.(tsx?|css)$/.test(f) && !/\.test\.tsx?$/.test(f) && !f.includes("node_modules"))
      .map((f) => join(dir, f)));
}

function closeParen(s: string, open: number): number {
  let depth = 0;
  for (let i = open; i < s.length; i++) {
    if (s[i] === "(") depth++;
    else if (s[i] === ")" && --depth === 0) return i;
  }
  return s.length;
}

function cssHits(css: string): string[] {
  const text = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const hits: string[] = [];
  for (let at = text.indexOf(":has("); at >= 0; at = text.indexOf(":has(", at + 1)) {
    let i = closeParen(text, at + 4) + 1;
    while (i < text.length && !/[\s>+~{,]/.test(text[i])) i = text[i] === "(" ? closeParen(text, i) + 1 : i + 1;
    const rest = text.slice(i).trimStart();
    const start = Math.max(text.lastIndexOf("}", at), text.lastIndexOf(";", at), text.lastIndexOf(",", at)) + 1;
    const selector = text.slice(start, i).trim();
    if (rest !== "" && rest[0] !== "{" && rest[0] !== ",") { hits.push(selector); continue; }
    const open = text.indexOf("{", i);
    if (open < 0) continue;
    const body = text.slice(open + 1, text.indexOf("}", open));
    const nested = body.match(/(?:^|[;{])\s*([^;{}]+?)\s*\{/);
    if (nested && !/^&(?![\s>+~])/.test(nested[1])) hits.push(`${selector} { ${nested[1]}`);
  }
  return hits;
}

function variants(token: string): string[] {
  const parts: string[] = [];
  let depth = 0, from = 0;
  for (let i = 0; i < token.length; i++) {
    if (token[i] === "[" || token[i] === "(") depth++;
    else if (token[i] === "]" || token[i] === ")") depth--;
    else if (token[i] === ":" && depth === 0) { parts.push(token.slice(from, i)); from = i + 1; }
  }
  return parts;
}

function twHit(token: string): boolean {
  const vs = variants(token);
  if (vs.some((v) => /^(?:group|peer)-has-/.test(v))) return true;
  if (vs.some((v) => v.startsWith("[") && v.includes(":has(") && cssHits(v.slice(1, -1).replace(/_/g, " ")).length > 0)) return true;
  const has = vs.findIndex((v) => v.startsWith("has-"));
  return has >= 0 && vs.slice(has + 1).some((v) => /^\[&[^\]]*[_>+~]/.test(v));
}

function nonSubjectHas(file: string, text: string): string[] {
  const tw = text.split(/[\s"`]+/).map((t) => t.replace(/^[(',]+|[)',;]+$/g, "")).filter(twHit);
  return file.endsWith(".css") ? [...cssHits(text.replace(/@apply[^;]*;/g, "")), ...tw] : tw;
}

// Fixtures are split so Tailwind's source scan never sees a whole class and emits the rule this test bans.
const G = "group-", P = "peer-", H = "has-", HP = ":has(";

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
  ])("%s %s", (file, text, want) => {
    expect(nonSubjectHas(file, text)).toEqual(want);
  });

  it("app sources use no non-subject :has()", () => {
    const hits = sources().flatMap((f) => nonSubjectHas(f, readFileSync(join(APP, f), "utf8")).map((h) => `${f}: ${h}`));
    expect(hits).toEqual([]);
  });
});
