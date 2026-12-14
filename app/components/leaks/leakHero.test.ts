import { describe, expect, it } from "vitest";

import { realShapeLeaks } from "@/app/creators/leaks/leakPageHarness";

import { numberLine, numberLineShown, topSites } from "./leakHero";
import { clock } from "./offerVideo";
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
    ["loaded rows exceed the roster total", COUNTS, rows(100), true, { total: "100+", fresh: "+3 new", live: 8 }],
    ["rows not loaded yet, no chip", { ...COUNTS, newToday: null }, null, false, { total: "78", fresh: null, live: 8 }],
    ["no counts but rows: total only", null, rows(40), true, { total: "40+", fresh: null, live: null }],
    ["checked with zero rows reads 0 Leaks", null, [], false, { total: "0", fresh: null, live: null }],
    ["no counts and no rows read", null, null, false, null],
  ])("%s", (_, counts, listed, more, want) => {
    expect(numberLine(counts, listed, more)).toEqual(want);
  });
});

describe("numberLineShown", () => {
  const ZERO: ListCounts = { live: 0, cached: 0, gone: 0, listed: 0, not_checked: 0, found_on_first_scan: 0, came_back_30d: 0, newToday: null };
  it.each<[string, ListCounts | null, unknown[] | null, boolean, boolean]>([
    ["unchecked with zero counts hides", ZERO, [], false, false],
    ["unchecked with no counts and no rows hides", null, null, false, false],
    ["unchecked with seeded counts shows", { ...ZERO, live: 3 }, [], false, true],
    ["unchecked with rows but no counts shows", null, [1, 2, 3], false, true],
    ["unchecked with rows and zero seeded counts shows", ZERO, [1], false, true],
    ["checked with zero shows", ZERO, [], true, true],
  ])("%s", (_, counts, listed, checked, want) => {
    expect(numberLineShown(counts, listed, checked)).toBe(want);
  });
});

describe("clock", () => {
  it.each([[57, "0:57"], [57.4, "0:57"], [61, "1:01"], [0, "0:00"], [-3, "0:00"], [600, "10:00"]])("%s s -> %s", (s, want) => {
    expect(clock(s)).toBe(want);
  });
});

describe("pages and sites behind the link total (owner 12-06)", () => {
  it("folds numbered pages of one gallery, keeps distinct numeric posts, and leaves search pages out", async () => {
    const { spread, pageKey, numberLine } = await import("./leakHero");
    expect(pageKey("https://www.gallery-a.example/en/novavale/12", "numbered")).toBe("gallery-a.example/en/novavale");
    expect(pageKey("https://site.example/models/x/page/3/")).toBe("site.example/models/x");
    expect(pageKey("https://site.example/m/x?page=4")).toBe("site.example/m/x");
    expect(pageKey("https://site.example/post/101", "post")).toBe("site.example/post/101");
    expect(pageKey("https://site.example/post/102", "post")).toBe("site.example/post/102");
    expect(pageKey("https://blog.example/?p=101", "unknown")).toBe("blog.example?p=101");
    expect(pageKey("https://blog.example/?p=202", "unknown")).toBe("blog.example?p=202");
    const leaks = [
      { url: "https://gallery-a.example/en/novavale", leak_site: "gallery-a.example", page_kind: "unknown" as const },
      { url: "https://gallery-a.example/en/novavale/2", leak_site: "gallery-a.example", page_kind: "numbered" as const },
      { url: "https://forum-b.example/post/101", leak_site: "forum-b.example", page_kind: "post" as const },
      { url: "https://forum-b.example/post/102", leak_site: "forum-b.example", page_kind: "post" as const },
      { url: "https://forum-b.example/search?q=novavale", leak_site: "forum-b.example", page_kind: "search" as const },
    ];
    expect(spread(leaks)).toEqual({ sites: 2, pages: 3, search: 1 });
    expect(numberLine(null, leaks, false)?.spread).toBe("on 2 sites · 3 pages");
    expect(numberLine(null, leaks, true)?.spread).toBe("on 2+ sites · 3+ pages");
  });
});
