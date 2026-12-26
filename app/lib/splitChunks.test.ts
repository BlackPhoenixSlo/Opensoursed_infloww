// @vitest-environment node
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";

import { afterAll, beforeAll, expect, it } from "vitest";
import { PHASE_PRODUCTION_BUILD } from "next/constants";

import config from "../next.config";

const require = createRequire(import.meta.url);
type Mod = { resource?: string };
type Compilation = { errors: unknown[]; modules: Set<Mod>; chunkGraph: { getModuleChunks: (m: Mod) => { name?: string }[] } };
type Compile = (cfg: object, cb: (err: Error | null, stats: { compilation: Compilation }) => void) => void;
type Hook = (cfg: object, ctx: { dev: boolean; isServer: boolean }) => { optimization: { splitChunks: unknown } };

const PAGES = Array.from({ length: 9 }, (_, i) => `p${i}`);
const hook = () => config(PHASE_PRODUCTION_BUILD).webpack as unknown as Hook;
let dir: string;
const chunksOf: Record<string, string[]> = {};

beforeAll(async () => {
  dir = mkdtempSync(path.join(tmpdir(), "split-"));
  const write = (name: string, src: string) => writeFileSync(path.join(dir, `${name}.js`), src);
  write("layoutDep", "export const layoutDep = () => 1;");
  write("small", "export const small = () => 2;");
  write("big", `// ${"x".repeat(5000)}\nexport const big = () => 3;`);
  write("layout", 'import { layoutDep } from "./layoutDep"; console.log(layoutDep());');
  for (const p of PAGES) {
    const big = p === "p0" || p === "p1" ? 'import { big } from "./big"; console.log(big());' : "";
    write(p, `import { layoutDep } from "./layoutDep"; import { small } from "./small"; ${big} console.log(layoutDep(), small());`);
  }
  const { webpack } = require("next/dist/compiled/webpack/webpack") as { webpack: Compile };
  const cfg = hook()({
    mode: "production", target: "web", context: dir, output: { path: path.join(dir, "out") },
    entry: { "app/layout": "./layout.js", ...Object.fromEntries(PAGES.map((p) => [`app/${p}/page`, `./${p}.js`])) },
    optimization: { minimize: false, concatenateModules: false, splitChunks: { chunks: "all", cacheGroups: {} } },
  }, { dev: false, isServer: false });
  const { errors, modules, chunkGraph } = await new Promise<Compilation>((ok, no) => {
    webpack(cfg, (err, stats) => (err ? no(err) : ok(stats.compilation)));
  });
  expect(errors).toEqual([]);
  for (const m of modules) {
    chunksOf[path.basename(m.resource ?? "", ".js")] = chunkGraph.getModuleChunks(m).map((c) => c.name ?? "unnamed");
  }
});
afterAll(() => rmSync(dir, { recursive: true, force: true }));

it("ships a layout module and a small widely shared module once, in the shell chunk", () => {
  expect(chunksOf.layoutDep).toEqual(["shell"]);
  expect(chunksOf.small).toEqual(["shell"]);
});

it("keeps a big module off the pages that never use it", () => {
  expect(chunksOf.big.length).toBeGreaterThan(0);
  expect(chunksOf.big).not.toContain("shell");
});

it("leaves the server and dev bundles alone", () => {
  for (const ctx of [{ dev: false, isServer: true }, { dev: true, isServer: false }]) {
    expect(hook()({ optimization: { splitChunks: "own" } }, ctx).optimization.splitChunks).toBe("own");
  }
});

it("production uses webpack: Turbopack copies shared modules into many chunks and has no split setting", () => {
  expect((require("../package.json") as { scripts: { build: string } }).scripts.build).toMatch(/--webpack$/);
});

it("no app module is imported only for its side effects, so package.json may let webpack drop unused ones", () => {
  expect((require("../package.json") as { sideEffects: string[] }).sideEffects).toEqual(["*.css"]);
  const root = path.resolve(__dirname, "..");
  const bare = ["app", "components", "contexts", "hooks", "lib", "plugins"].flatMap((d) =>
    readdirSync(path.join(root, d), { recursive: true, encoding: "utf8" })
      .filter((f) => /\.(tsx?|js)$/.test(f) && !/\.test\./.test(f))
      .flatMap((f) => [...readFileSync(path.join(root, d, f), "utf8").matchAll(/^import\s+["']([^"']+)["']/gm)].map((m) => m[1])));
  expect(bare.filter((s) => !s.endsWith(".css"))).toEqual([]);
});
