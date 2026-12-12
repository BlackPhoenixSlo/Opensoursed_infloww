import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";

import { afterEach, describe, expect, it } from "vitest";

type Build = { files: string[]; retired: number | null };
type State = { live: string; builds: Record<string, Build> };
const { plan, run, KEEP_MS, MAX_BUILDS } = createRequire(import.meta.url)("./staticKeep.js") as {
  plan: (s: State | null, live: string, files: string[], now: number) => { state: State; keep: Set<string>; dropped: string[] };
  run: (o: { dist: string; keepDir: string; now?: number }) => string;
  KEEP_MS: number;
  MAX_BUILDS: number;
};

const H = 3600 * 1000;
const NOW = 1_000 * KEEP_MS;
const retiredAgo = (h: number): Build => ({ files: [`${h}.js`], retired: NOW - h * H });

describe("plan", () => {
  it.each([
    ["first start keeps only the live build", null, [], []],
    ["the build that was live is retired now and kept", { live: "a", builds: { a: { files: ["a.js"], retired: null } } }, ["a"], []],
    ["the two newest previous builds stay however old", { live: "x", builds: { p1: retiredAgo(100), p2: retiredAgo(200), p3: retiredAgo(300) } }, ["p1", "p2"], ["p3"]],
    ["a third previous build younger than 24 h stays", { live: "x", builds: { p1: retiredAgo(1), p2: retiredAgo(2), p3: retiredAgo(23) } }, ["p1", "p2", "p3"], []],
    ["a third previous build 24 h or older goes", { live: "x", builds: { p1: retiredAgo(1), p2: retiredAgo(2), p3: retiredAgo(24) } }, ["p1", "p2"], ["p3"]],
  ] as const)("%s", (_, state, kept, dropped) => {
    const out = plan(state as State | null, "live", ["live.js"], NOW);
    expect(Object.keys(out.state.builds).sort()).toEqual(["live", ...kept].sort());
    expect(out.state.builds.live).toEqual({ files: ["live.js"], retired: null });
    expect(out.dropped.sort()).toEqual([...dropped].sort());
  });

  it("caps the store at MAX_BUILDS even inside 24 h", () => {
    const builds = Object.fromEntries(Array.from({ length: 20 }, (_, i) => [`p${i}`, retiredAgo(i / 10)]));
    const out = plan({ live: "x", builds }, "live", ["live.js"], NOW);
    expect(Object.keys(out.state.builds)).toHaveLength(MAX_BUILDS);
    expect(out.state.builds.p0).toBeDefined();
    expect(out.state.builds.p19).toBeUndefined();
  });

  it("a rollback to a kept build makes it live and retires the one before", () => {
    const out = plan({ live: "b", builds: { b: { files: ["b.js"], retired: null }, a: retiredAgo(5) } }, "a", ["a.js"], NOW);
    expect(out.state.builds.a.retired).toBeNull();
    expect(out.state.builds.b.retired).toBe(NOW);
  });

  it("keep is the union of kept builds' files", () => {
    const out = plan({ live: "x", builds: { p1: { files: ["s.js", "p1.js"], retired: NOW - H } } }, "live", ["s.js", "live.js"], NOW);
    expect([...out.keep].sort()).toEqual(["live.js", "p1.js", "s.js"]);
  });
});

describe("run", () => {
  const dirs: string[] = [];
  afterEach(() => dirs.splice(0).forEach((d) => fs.rmSync(d, { recursive: true, force: true })));

  function build(id: string, files: Record<string, string>): string {
    const dist = fs.mkdtempSync(path.join(os.tmpdir(), `sk-${id}-`));
    dirs.push(dist);
    fs.writeFileSync(path.join(dist, "BUILD_ID"), `${id}\n`);
    for (const [f, body] of Object.entries(files)) {
      fs.mkdirSync(path.dirname(path.join(dist, "static", f)), { recursive: true });
      fs.writeFileSync(path.join(dist, "static", f), body);
    }
    return dist;
  }
  const has = (dist: string, f: string) => fs.existsSync(path.join(dist, "static", f));

  it("is off without the keep dir and touches nothing", () => {
    const a = build("a", { "chunks/a.js": "a" });
    expect(run({ dist: a, keepDir: path.join(a, "nope") })).toMatch(/^off/);
    expect(fs.readdirSync(path.join(a, "static", "chunks"))).toEqual(["a.js"]);
  });

  it("serves old builds' files beside the live build's and prunes by rule", () => {
    const keep = fs.mkdtempSync(path.join(os.tmpdir(), "sk-keep-"));
    dirs.push(keep);
    const ids = ["a", "b", "c", "d"];
    const dists = ids.map((id) => build(id, { [`chunks/${id}.js`]: id, "chunks/shared.js": "s", [`${id}/_buildManifest.js`]: id }));
    const day = KEEP_MS;
    dists.forEach((d, i) => run({ dist: d, keepDir: keep, now: NOW + i * 2 * day }));
    const d = dists[3];
    expect(has(d, "chunks/b.js") && has(d, "chunks/c.js") && has(d, "b/_buildManifest.js")).toBe(true);
    expect(has(d, "chunks/a.js")).toBe(false);
    expect(fs.existsSync(path.join(keep, "static", "chunks", "a.js"))).toBe(false);
    expect(fs.existsSync(path.join(keep, "static", "a"))).toBe(false);
    expect(fs.readFileSync(path.join(keep, "static", "chunks", "shared.js"), "utf8")).toBe("s");
  });

  it("a file missing from the store is skipped and counted; every other old file is still served", () => {
    const keep = fs.mkdtempSync(path.join(os.tmpdir(), "sk-keep-"));
    dirs.push(keep);
    const [a, b, c] = ["a", "b", "c"].map((id) => build(id, { [`chunks/${id}.js`]: id, [`chunks/${id}2.js`]: id }));
    run({ dist: a, keepDir: keep, now: NOW });
    run({ dist: b, keepDir: keep, now: NOW + 1 });
    fs.unlinkSync(path.join(keep, "static", "chunks", "a.js"));
    const msg = run({ dist: c, keepDir: keep, now: NOW + 2 });
    expect(has(c, "chunks/a2.js") && has(c, "chunks/b.js") && has(c, "chunks/b2.js")).toBe(true);
    expect(has(c, "chunks/a.js")).toBe(false);
    expect(msg).toMatch(/1 missing/);
    expect(JSON.parse(fs.readFileSync(path.join(keep, "state.json"), "utf8")).live).toBe("c");
  });

  it("leaves no pid-named temp file behind", () => {
    const keep = fs.mkdtempSync(path.join(os.tmpdir(), "sk-keep-"));
    dirs.push(keep);
    const [a, b] = ["a", "b"].map((id) => build(id, { [`chunks/${id}.js`]: id }));
    run({ dist: a, keepDir: keep, now: NOW });
    run({ dist: b, keepDir: keep, now: NOW + 1 });
    const all = [keep, b].flatMap((d) => fs.readdirSync(d, { recursive: true }) as string[]);
    expect(all.filter((f) => f.endsWith(".tmp"))).toEqual([]);
  });

  it("a state.json.tmp left at the fixed name (crashed start, other writer) does not block the state write", () => {
    const keep = fs.mkdtempSync(path.join(os.tmpdir(), "sk-keep-"));
    dirs.push(keep);
    const [a, b] = ["a", "b"].map((id) => build(id, { [`chunks/${id}.js`]: id }));
    run({ dist: a, keepDir: keep, now: NOW });
    fs.mkdirSync(path.join(keep, "state.json.tmp"));
    run({ dist: b, keepDir: keep, now: NOW + 1 });
    expect(JSON.parse(fs.readFileSync(path.join(keep, "state.json"), "utf8")).live).toBe("b");
  });

  it("a restarted container does not count the old files it was given as its own", () => {
    const keep = fs.mkdtempSync(path.join(os.tmpdir(), "sk-keep-"));
    dirs.push(keep);
    const [a, b] = ["a", "b"].map((id) => build(id, { [`chunks/${id}.js`]: id }));
    run({ dist: a, keepDir: keep, now: NOW });
    run({ dist: b, keepDir: keep, now: NOW + 1 });
    run({ dist: b, keepDir: keep, now: NOW + 2 });
    const state = JSON.parse(fs.readFileSync(path.join(keep, "state.json"), "utf8")) as State;
    expect(state.builds.b.files).toEqual(["chunks/b.js"]);
  });
});
