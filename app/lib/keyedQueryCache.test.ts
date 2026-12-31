import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { QueryCache, QueryClient, type QueryFilters } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { createAppQueryClient } from "@/components/providers";
import { KeyedQueryCache } from "./keyedQueryCache";

function filled(cache: QueryCache, n: number) {
  const qc = new QueryClient({ queryCache: cache });
  for (let i = 0; i < n; i++) qc.setQueryData(["of-user", "acct", i], { id: i });
  qc.setQueryData(["chats", { b: 2, a: 1 }], []);
  return qc;
}

const CASES: [string, QueryFilters & { queryKey: readonly unknown[] }][] = [
  ["hit", { queryKey: ["of-user", "acct", 7], exact: true }],
  ["object key in another order", { queryKey: ["chats", { a: 1, b: 2 }], exact: true }],
  ["miss", { queryKey: ["of-user", "acct", 999], exact: true }],
  ["a prefix is not an exact key", { queryKey: ["of-user", "acct"], exact: true }],
  ["prefix", { queryKey: ["of-user", "acct"], exact: false }],
  ["other filters still apply", { queryKey: ["of-user", "acct", 7], exact: true, type: "active" }],
  ["explicit exact: undefined matches by prefix", { queryKey: ["of-user", "acct"], exact: undefined }],
  ["stale: true", { queryKey: ["of-user", "acct", 7], exact: true, stale: true }],
  ["stale: false", { queryKey: ["of-user", "acct", 7], exact: true, stale: false }],
  ["fetchStatus: idle", { queryKey: ["of-user", "acct", 7], exact: true, fetchStatus: "idle" }],
  ["fetchStatus: fetching", { queryKey: ["of-user", "acct", 7], exact: true, fetchStatus: "fetching" }],
  ["predicate still applies", { queryKey: ["of-user", "acct", 7], exact: true, predicate: () => false }],
];

const APP = resolve(__dirname, "..");

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
    const p = join(dir, d.name);
    if (d.isDirectory()) return d.name === "node_modules" ? [] : sources(p);
    return /\.tsx?$/.test(d.name) && !/\.test\.tsx?$/.test(d.name) ? [p] : [];
  });
}

describe("KeyedQueryCache", () => {
  it.each(CASES)("answers like the stock cache: %s", (_name, filters) => {
    const stock = filled(new QueryCache(), 20).getQueryCache();
    const keyed = filled(new KeyedQueryCache(), 20).getQueryCache();
    expect(keyed.find(filters)?.queryHash).toBe(stock.find(filters)?.queryHash);
    expect(keyed.findAll(filters).map((q) => q.queryHash)).toEqual(stock.findAll(filters).map((q) => q.queryHash));
  });

  it("the app's client reads an exact key without walking the cache", async () => {
    const qc = createAppQueryClient();
    for (let i = 0; i < 300; i++) qc.setQueryData(["of-user", "acct", i], { id: i });
    const walk = vi.spyOn(qc.getQueryCache(), "getAll");
    const key = ["of-user", "acct", 299];
    expect(qc.getQueryCache().find({ queryKey: key })?.state.data).toEqual({ id: 299 });
    await qc.cancelQueries({ queryKey: key, exact: true });
    expect(qc.isFetching({ queryKey: key, exact: true })).toBe(0);
    expect(walk).not.toHaveBeenCalled();
    qc.clear();
  });

  it("every query is stored under hashKey(queryKey): no source sets queryKeyHashFn", () => {
    const setters = ["app", "components", "contexts", "hooks", "lib", "plugins"].map((r) => join(APP, r))
      .filter((d) => !d.endsWith("plugins") || existsSync(d)).flatMap(sources)
      .filter((f) => readFileSync(f, "utf8").includes("queryKeyHashFn")).map((f) => relative(APP, f));
    expect(setters).toEqual([]);
  });
});
