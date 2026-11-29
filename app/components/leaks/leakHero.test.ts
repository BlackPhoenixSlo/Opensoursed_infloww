import { describe, expect, it } from "vitest";

import { realShapeLeaks } from "@/app/creators/leaks/leakPageHarness";

import { clock, numberLine, topSites } from "./leakHero";
import type { ListCounts } from "./leakView";

const COUNTS: ListCounts = {
  live: 8, cached: 30, gone: 25, listed: 9, not_checked: 6, found_on_first_scan: 58, came_back_30d: 0, newToday: { n: 3, partial: false },
};

describe("topSites", () => {
  it("tallies the same rows, most Leaks first, ties by name, top 5", () => {
    const rows = ["b.example", "a.example", "www.b.example", "c.example", "d.example", "e.example", "f.example", "a.example", "b.example"]
      .map((leak_site) => ({ leak_site }));
    expect(topSites(rows)).toEqual({
      top: [{ site: "b.example", n: 3 }, { site: "a.example", n: 2 }, { site: "c.example", n: 1 }, { site: "d.example", n: 1 }, { site: "e.example", n: 1 }],
      sites: 6,
    });
  });

  it("real-shape data: every site's count adds up to the Leak total, and the top 5 lead", () => {
    const leaks = realShapeLeaks();
    const all = topSites(leaks, Infinity);
    expect(all.sites).toBe(12);
    expect(all.top.reduce((sum, s) => sum + s.n, 0)).toBe(leaks.length);
    const { top } = topSites(leaks);
    expect(top).toEqual(all.top.slice(0, 5));
    expect(Math.min(...top.map((s) => s.n))).toBeGreaterThanOrEqual(Math.max(...all.top.slice(5).map((s) => s.n)));
  });

  it("no rows, no sites", () => expect(topSites([])).toEqual({ top: [], sites: 0 }));
});

describe("numberLine", () => {
  const rows = (n: number) => Array.from({ length: n }, (_, i) => i);
  it.each<[string, ListCounts | null, number[] | null, boolean, ReturnType<typeof numberLine>]>([
    ["counts give total, new and live", COUNTS, rows(78), false, { total: "78", fresh: "+3 new", live: 8 }],
    ["nothing new today, no chip", { ...COUNTS, newToday: { n: 0, partial: false } }, rows(78), false, { total: "78", fresh: null, live: 8 }],
    ["partial new reads N+", { ...COUNTS, newToday: { n: 2, partial: true } }, rows(50), true, { total: "78", fresh: "+2+ new", live: 8 }],
    ["rows not loaded yet, no chip", { ...COUNTS, newToday: null }, null, false, { total: "78", fresh: null, live: 8 }],
    ["no counts but rows: total only", null, rows(40), true, { total: "40+", fresh: null, live: null }],
    ["checked with zero rows reads 0 Leaks", null, [], false, { total: "0", fresh: null, live: null }],
    ["no counts and no rows read", null, null, false, null],
  ])("%s", (_, counts, listed, more, want) => {
    expect(numberLine(counts, listed, more)).toEqual(want);
  });
});

describe("clock", () => {
  it.each([[57, "0:57"], [57.4, "0:57"], [61, "1:01"], [0, "0:00"], [-3, "0:00"], [600, "10:00"]])("%s s -> %s", (s, want) => {
    expect(clock(s)).toBe(want);
  });
});
