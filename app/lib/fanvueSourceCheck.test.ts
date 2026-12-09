import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const APP = resolve(__dirname, "..");
const ROOTS = ["app/fanvue-manager", "components/fanvue-manager"];
const LIB_PREFIX = "fanvueManager";

type Rule = { name: string; re: RegExp; codeOnly?: true; allow?: readonly string[] };
const RULES: Rule[] = [
  { name: "colour literal", re: /#[0-9a-fA-F]{3,8}\b|rgba?\(/, codeOnly: true },
  { name: "dark: variant", re: /\bdark:/, codeOnly: true },
  { name: "Fanvue host", re: /fanvue\.com/ },
  { name: "CSS or font import", re: /@font-face|import .*\.(css|woff2?|ttf|otf)\b/ },
  { name: "mirror import", re: /FanslyMirror|ofMirror|of-mirror|fansly-mirror|OfManagerChrome/ },
  { name: "Relay write", re: /relay\.(post|put|patch|delete)\(/, allow: [
    "components/fanvue-manager/listWrites.ts", "components/fanvue-manager/chatRead.ts", "components/fanvue-manager/massWrites.ts",
  ] },
  { name: "forced refresh", re: /refresh: ?true|useRevalidate/ },
];

function sourceHits(file: string, text: string): string[] {
  const isTest = /\.test\.[jt]sx?$/.test(file);
  return RULES.filter((r) => !(r.codeOnly && isTest) && !r.allow?.includes(file) && r.re.test(text)).map((r) => r.name);
}

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? walk(p) : /\.(ts|tsx|css)$/.test(n) ? [p] : [];
  });
}

const managerFiles = () => [
  ...ROOTS.flatMap((r) => walk(join(APP, r))),
  ...readdirSync(join(APP, "lib")).filter((n) => n.startsWith(LIB_PREFIX)).map((n) => join(APP, "lib", n)),
];

describe("Fanvue Manager source check", () => {
  const planted: [string, string][] = [
    ["colour literal", 'className="text-[#ff00aa]"'],
    ["colour literal", "style={{ color: 'rgb(1, 2, 3)' }}"],
    ["colour literal", "fill: rgba(0,0,0,.5)"],
    ["dark: variant", 'className="dark:bg-bg"'],
    ["Fanvue host", 'src="https://www.fanvue.com/logo.svg"'],
    ["CSS or font import", 'import "./fanvue.css";'],
    ["CSS or font import", 'import font from "./brand.woff2";'],
    ["CSS or font import", "@font-face { font-family: X }"],
    ["mirror import", 'import { FanslyMirrorChrome } from "@/components/fansly-manager/FanslyMirrorChrome";'],
    ["mirror import", 'import { moneyOf } from "@/lib/ofMirrorMoney";'],
    ["mirror import", 'import x from "@/lib/fansly-mirror-route";'],
    ["mirror import", 'import { OfManagerChrome } from "x";'],
    ["Relay write", 'relay.post("/api/of/v2/chats/1/messages", {})'],
    ["Relay write", "relay.delete(`/x`)"],
    ["forced refresh", "fanvueQuery(reads, id, \"chats\", { refresh: true })"],
    ["forced refresh", "const revalidate = useRevalidate();"],
  ];
  it.each(planted)("flags a planted %s: %s", (rule, line) => {
    expect(sourceHits("components/fanvue-manager/X.tsx", line)).toContain(rule);
  });

  it.each([
    'className="bg-bg-elev-1 text-fg border-border text-accent"',
    'data-oi-control="/home#period"',
    "relay.get(\"/api/of/v2/users/me\")",
    "refresh: false",
    'href="/fanvue-manager/home"',
  ])("leaves a clean line alone: %s", (line) => {
    expect(sourceHits("components/fanvue-manager/X.tsx", line)).toEqual([]);
  });

  it("colour and dark: rules skip test files; the rest apply to them", () => {
    expect(sourceHits("components/fanvue-manager/X.test.tsx", 'className="text-[#ff00aa] dark:x"')).toEqual([]);
    expect(sourceHits("components/fanvue-manager/X.test.tsx", 'relay.put("/x")')).toEqual(["Relay write"]);
  });

  it("Relay writes pass only in the list writes module", () => {
    expect(sourceHits("components/fanvue-manager/listWrites.ts", 'relay.post("/api/of/v2/lists", {})')).toEqual([]);
    expect(sourceHits("components/fanvue-manager/FanvueLists.tsx", 'relay.post("/api/of/v2/lists", {})')).toEqual(["Relay write"]);
  });

  it("the real Manager files are clean", () => {
    const files = managerFiles();
    expect(files.length).toBeGreaterThan(5);
    const hits = files.flatMap((f) => sourceHits(relative(APP, f), readFileSync(f, "utf8")).map((h) => `${relative(APP, f)}: ${h}`));
    expect(hits).toEqual([]);
  });
});
