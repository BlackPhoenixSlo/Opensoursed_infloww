import { describe, expect, it } from "vitest";

import { realShapeLeaks } from "@/app/creators/leaks/leakPageHarness";

import { clock, DESK_SLOTS, heroTiles, legendPills, moreLabel, numberLine, PHONE_SLOTS, topSites } from "./leakHero";
import { previewTiles, type Tile } from "./leakPreview";
import type { Leak, LeakPill, ListCounts } from "./leakView";

const NOW = new Date("2026-11-28T10:00:00Z");
const tile = (id: string, site: string, pill: LeakPill, thumb = true): Tile => ({
  key: `acc-a:${id}`, leakId: id, accountId: "acc-a", site, title: id, url: `https://${site}/${id}`, kind: "Image set", pill, seen: "",
  thumb, vertical: thumb ? "images" : null,
});
const ids = (tiles: Tile[]) => tiles.map((t) => t.leakId);
const COUNTS: ListCounts = {
  live: 8, cached: 30, gone: 25, listed: 9, not_checked: 6, found_on_first_scan: 58, came_back_30d: 0, newToday: { n: 3, partial: false },
};

describe("heroTiles", () => {
  it.each<[string, Tile[], number, string[]]>([
    ["live first, then the rest by pill", [tile("g", "a.example", "gone"), tile("c", "b.example", "cached"), tile("l", "c.example", "live")], 8,
      ["l", "c", "g"]],
    ["one per domain before any second", [tile("a1", "a.example", "live"), tile("a2", "a.example", "live"), tile("b1", "b.example", "cached")], 8,
      ["a1", "b1", "a2"]],
    ["www and case fold into one domain", [tile("w1", "www.A.example", "live"), tile("w2", "a.example", "live"), tile("b", "b.example", "gone")], 8,
      ["w1", "b", "w2"]],
    ["each round ranks its own tiles", [tile("a1", "a.example", "live"), tile("a2", "a.example", "gone"), tile("b1", "b.example", "cached"),
      tile("b2", "b.example", "cached")], 8, ["a1", "b1", "b2", "a2"]],
    ["caps at the slot count", ["a", "b", "c", "d"].map((s) => tile(s, `${s}.example`, "live")), 3, ["a", "b", "c"]],
  ])("%s", (_, tiles, slots, want) => {
    expect(ids(heroTiles(tiles, slots))).toEqual(want);
  });

  it("real-shape data (78 Leaks, 32 Google previews, 8 live): first 8 desktop and 6 phone tiles are real previews, one per domain", () => {
    const leaks = realShapeLeaks() as Leak[];
    const tiles = previewTiles(leaks, "acc-a", NOW, "UTC");
    expect([leaks.length, tiles.length, leaks.filter((l) => l.pill === "live").length]).toEqual([78, 32, 8]);
    const shown = heroTiles(tiles);
    expect(shown).toHaveLength(DESK_SLOTS);
    for (const n of [DESK_SLOTS, PHONE_SLOTS]) {
      const first = shown.slice(0, n);
      expect(first.every((t) => t.thumb)).toBe(true);
      expect(new Set(first.map((t) => t.site)).size).toBe(n);
    }
    expect(shown[0].pill).toBe("live");
  });
});

describe("moreLabel", () => {
  it.each<[number, number, boolean, string | null]>([
    [32, 8, false, "+25 more"], [32, 6, false, "+27 more"], [8, 8, false, null], [7, 6, false, "+2 more"], [6, 6, false, null], [0, 6, false, null],
    [32, 8, true, "+25+ more"], [6, 6, true, null],
  ])("%i previews in %i slots, more on server %s -> %s", (total, slots, more, want) => {
    expect(moreLabel(total, slots, more)).toBe(want);
  });
});

describe("legendPills", () => {
  it.each<[LeakPill[], LeakPill[]]>([
    [["live", "live"], []],
    [[], []],
    [["gone", "live", "cached"], ["live", "cached", "gone"]],
    [["not_checked"], ["not_checked"]],
  ])("%j -> %j", (pills, want) => {
    expect(legendPills(pills.map((pill) => ({ pill })))).toEqual(want);
  });
});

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
