import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import {
  chips, filterCount, foundCount, footer, INITIAL_VIEW, PHONE_LIMIT, leakKind, listCounts, listView, loadedLeaks, matches, megaLeaks, siteParts, viewMode,
  leakTabs, type LeakFilter, type LeakViewMode,
} from "./leakTable";
import { firstSeen, isNewToday, lastChecked, stripCells, type Leak, type LeakCounts, type ListCounts } from "./leakView";

const V1 = join(__dirname, "..", "..", "..", "service", "tests", "fixtures", "leak_tracker_v1");
const DRILL: Leak[] = JSON.parse(readFileSync(join(V1, "creator_leaks.json"), "utf8")).response.leaks;
const byId = (id: string) => DRILL.find((l) => l.leak_id === id)!;

const NOW = new Date("2026-11-27T12:00:00Z");
const MIA: LeakCounts = { cached: 1, came_back_30d: 1, found_on_first_scan: 3, gone: 0, listed: 1, live: 1, not_checked: 2 };
const ZERO: LeakCounts = { live: 0, cached: 0, gone: 0, listed: 0, not_checked: 0, found_on_first_scan: 0, came_back_30d: 0 };

describe("viewMode", () => {
  it.each([["list", "list"], ["mega", "mega"], ["google", "google"], [null, "google"], ["junk", "google"]] as const)("%s -> %s", (raw, want) => {
    expect(viewMode(raw)).toBe(want);
  });
});

describe("megaLeaks", () => {
  it("keeps only Mega packs, in order", () => {
    const rows = [{ ...DRILL[0], leak_id: "a", kind: "mega" }, { ...DRILL[0], leak_id: "b", kind: "page" }, { ...DRILL[0], leak_id: "c", kind: "mega" }];
    expect(megaLeaks(rows).map((l) => l.leak_id)).toEqual(["a", "c"]);
  });
});

describe("leakKind", () => {
  it.each([
    ["mega", null, "Folder"],
    ["telegram", null, "Channel"],
    ["page", null, "Page"],
    ["file_host", null, "Page"],
    ["page", "images", "Image set"],
    ["page", "videos", "Video"],
    ["media", null, "Image set"],
    ["media", "images", "Image set"],
    ["media", "videos", "Video"],
    ["mega", "videos", "Folder"],
    ["telegram", "images", "Channel"],
  ] as const)("%s with preview %s reads %s", (kind, vertical, want) => {
    expect(leakKind({ kind, preview: vertical && { vertical, seen_at: "2026-11-27T04:00:00Z" } })).toBe(want);
  });
});

describe("isNewToday", () => {
  const leak = (over: Partial<Leak>) => ({ found_on_first_scan: false, kind: "page", first_seen_at: "2026-11-27T04:00:00Z", ...over });
  it.each([
    ["found by a daily check today", {}, true],
    ["found on the first scan today", { found_on_first_scan: true }, false],
    ["a media twin found today", { kind: "media" }, false],
    ["found yesterday", { first_seen_at: "2026-11-26T23:59:00Z" }, false],
    ["unparseable date", { first_seen_at: "soon" }, false],
  ] as const)("%s → %s", (_, over, want) => {
    expect(isNewToday(leak(over), NOW, "UTC")).toBe(want);
  });

  it.each([
    ["yesterday in UTC is today in Tokyo", "2026-11-26T20:00:00Z", "Asia/Tokyo", true],
    ["today in UTC is yesterday in Los Angeles", "2026-11-27T04:00:00Z", "America/Los_Angeles", false],
    ["late today in Los Angeles", "2026-11-27T09:00:00Z", "America/Los_Angeles", true],
  ])("viewer's day, same as First seen: %s", (_, iso, tz, want) => {
    expect(isNewToday(leak({ first_seen_at: iso }), NOW, tz)).toBe(want);
    expect(firstSeen(iso, NOW, tz) === "Today").toBe(want);
  });

  it("on the golden drill-in only the daily-check page Leak reads new", () => {
    expect(DRILL.filter((l) => isNewToday(l, NOW, "UTC")).map((l) => l.leak_id)).toEqual(["lk_0004"]);
  });
});

describe("filterCount", () => {
  it.each([
    ["all", 5], ["live", 1], ["cached", 1], ["came_back", 1], ["new_today", 1], ["listed", 1], ["not_checked", 2], ["gone", 0],
  ] as [LeakFilter, number][])("%s → %d", (f, want) => {
    expect(filterCount(f, { ...MIA, newToday: { n: 1, partial: false } })?.n).toBe(want);
  });
});

describe("foundCount", () => {
  it.each<[LeakCounts | null, number, boolean, string]>([
    [MIA, 2, true, "5"],
    [null, 2, true, "2+"],
    [null, 2, false, "2"],
  ])("%j %d more=%s → %s", (c, n, more, want) => {
    expect(foundCount(c, n, more)).toBe(want);
  });
});

describe("chips", () => {
  const shape = (c: ReturnType<typeof chips>) => c.map((x) => `${x.label}${x.count === null ? "" : ` ${x.count.n}`}`);
  it.each([
    ["counts hide empty chips, All always stays", { ...MIA, newToday: { n: 1, partial: false } }, "all", ["All 5", "Live 1", "Cached 1", "Came back 1", "New today 1", "Listed 1", "Not checked yet 2"]],
    ["the active chip stays even at 0", { ...MIA, newToday: { n: 1, partial: false } }, "gone", ["All 5", "Live 1", "Cached 1", "Came back 1", "New today 1", "Listed 1", "Not checked yet 2", "Gone 0"]],
    ["nothing found leaves only All", { ...ZERO, newToday: { n: 0, partial: false } }, "all", ["All 0"]],
    ["no counts: chips without numbers, no Not checked yet", null, "all", ["All", "Live", "Cached", "Came back", "New today", "Listed", "Gone"]],
    ["no counts but Not checked yet active keeps it", null, "not_checked", ["All", "Live", "Cached", "Came back", "New today", "Listed", "Not checked yet", "Gone"]],
  ] as [string, ListCounts | null, LeakFilter, string[]][])("%s", (_, counts, active, want) => {
    expect(shape(chips(counts, active))).toEqual(want);
  });
});

describe("matches", () => {
  it.each([
    ["all", ["lk_0005", "lk_0004", "lk_0003", "lk_0001", "lk_0002"]],
    ["live", ["lk_0001"]],
    ["cached", ["lk_0002"]],
    ["listed", ["lk_0003"]],
    ["not_checked", ["lk_0005", "lk_0004"]],
    ["gone", []],
    ["came_back", ["lk_0001"]],
    ["new_today", ["lk_0004"]],
  ] as [LeakFilter, string[]][])("%s", (f, want) => {
    expect(DRILL.filter((l) => matches(l, f, NOW, "UTC")).map((l) => l.leak_id)).toEqual(want);
  });
});

describe("listCounts", () => {
  const pick = (c: ListCounts | null) => c && [c.newToday?.n ?? null, c.came_back_30d, c.live, c.gone, c.not_checked, c.found_on_first_scan];
  const OFF: LeakCounts = { ...MIA, came_back_30d: 2, live: 7, gone: 4, not_checked: 9, found_on_first_scan: 8 };
  it.each<[string, LeakCounts | null, Leak[] | null, boolean, string, (number | null)[] | null]>([
    ["pages remain: service counts, New today from the rows", OFF, DRILL, true, "UTC", [1, 2, 7, 4, 9, 8]],
    ["pages remain: New today follows the viewer's day", OFF, DRILL, true, "America/Los_Angeles", [0, 2, 7, 4, 9, 8]],
    ["pages remain, no qualifying row: 0", OFF, DRILL.filter((l) => l.leak_id !== "lk_0004"), true, "UTC", [0, 2, 7, 4, 9, 8]],
    ["every page in: every count from the rows", OFF, DRILL, false, "UTC", [1, 1, 1, 0, 2, 3]],
    ["every page in, viewer's day", OFF, DRILL, false, "America/Los_Angeles", [0, 1, 1, 0, 2, 3]],
    ["every page in, nothing loaded: all 0", OFF, [], false, "UTC", [0, 0, 0, 0, 0, 0]],
    ["rows not loaded or unreachable: local count unknown", OFF, null, false, "UTC", [null, 2, 7, 4, 9, 8]],
    ["no service counts stays unknown", null, DRILL, false, "UTC", null],
  ])("%s", (_, counts, leaks, hasNext, tz, want) => {
    expect(pick(listCounts(counts, leaks, hasNext, NOW, tz))).toEqual(want);
  });

  it("keeps the local count partial when the first page contains only newer nonqualifying rows", () => {
    const first = Array.from({ length: 100 }, (_, i) => ({
      ...byId("lk_0004"), leak_id: `newer_${i}`, kind: "media", first_seen_at: "2026-11-27T08:00:00Z",
    }));
    const tally = listCounts(MIA, first, true, NOW, "UTC")!;
    expect(chips(tally, "all").find((c) => c.filter === "new_today")).toMatchObject({ count: { n: 0, partial: true } });
    expect(tally.newToday).toEqual({ n: 0, partial: true });
    expect(listCounts(MIA, [...first, byId("lk_0004")], false, NOW, "UTC")?.newToday?.n).toBe(1);
  });

  it.each<[string, Date, string, number]>([
    ["UTC viewer at noon", NOW, "UTC", 1],
    ["Los Angeles viewer at 10:00 local", new Date("2026-11-27T18:00:00Z"), "America/Los_Angeles", 0],
    ["Tokyo viewer at 08:00 local", new Date("2026-11-27T23:00:00Z"), "Asia/Tokyo", 0],
  ])("strip, New today chip, rows and footer agree: %s", (_, now, tz, want) => {
    for (const hasNext of [true, false]) {
      const tally = listCounts(MIA, DRILL, hasNext, now, tz)!;
      const strip = stripCells(tally, { new: 1, gone: 0 }, "all")!.find((c) => c.key === "new")!.value;
      const rows = DRILL.filter((l) => matches(l, "new_today", now, tz));
      const f = footer({ loaded: rows.length, total: filterCount("new_today", tally)?.n ?? null, all: true, hasNext: false });
      expect([strip, filterCount("new_today", tally)?.n ?? null, rows.length, f.of]).toEqual([want, want, want, want]);
      expect(rows.every((l) => firstSeen(l.first_seen_at, now, tz) === "Today")).toBe(true);
    }
  });

  it("every page in: strip Came back and Up now match their chips", () => {
    const tally = listCounts({ ...MIA, came_back_30d: 4, live: 6 }, DRILL, false, NOW, "UTC")!;
    const cells = Object.fromEntries(stripCells(tally, { new: 1, gone: 0 }, "all")!.map((c) => [c.key, c.value]));
    expect([cells.back, cells.up]).toEqual([filterCount("came_back", tally)?.n, tally.live + tally.cached]);
    expect([cells.back, cells.up]).toEqual([1, 2]);
  });
});

describe("loadedLeaks", () => {
  const page = (leaks: Leak[] | null) => ({ leaks, next_cursor: null, stale: false });
  it.each<[string, Parameters<typeof loadedLeaks>[0], string[] | null]>([
    ["no data yet", undefined, null],
    ["unreachable first page", [page(null)], null],
    ["pages flatten", [page(DRILL.slice(0, 2)), page(DRILL.slice(2, 3))], ["lk_0005", "lk_0004", "lk_0003"]],
  ])("%s", (_, pages, want) => {
    expect(loadedLeaks(pages)?.map((l) => l.leak_id) ?? null).toEqual(want);
  });
});

describe("listView", () => {
  it.each([
    ["picking a chip keeps Show all", { filter: "all", all: true }, { type: "filter", filter: "live" }, { filter: "live", all: true }],
    ["Show all expands", INITIAL_VIEW, { type: "showAll" }, { filter: "all", all: true }],
    ["Show all twice is a no-op", { filter: "gone", all: true }, { type: "showAll" }, { filter: "gone", all: true }],
  ] as const)("%s", (_, state, action, want) => {
    expect(listView(state, action)).toEqual(want);
  });

  it("returns the same state when nothing changes", () => {
    expect(listView(INITIAL_VIEW, { type: "filter", filter: "all" })).toBe(INITIAL_VIEW);
  });
});

describe("footer", () => {
  it.each([
    ["few rows, all loaded", { loaded: 4, total: 4, all: false, hasNext: false }, { shown: 4, of: 4, more: false, showAll: false, autoLoad: false }],
    ["first 10 of a known total", { loaded: 100, total: 240, all: false, hasNext: true }, { shown: 10, of: 240, more: true, showAll: true, autoLoad: false }],
    ["Show all loads the rest", { loaded: 100, total: 240, all: true, hasNext: true }, { shown: 100, of: 240, more: true, showAll: false, autoLoad: true }],
    ["Show all done", { loaded: 240, total: 240, all: true, hasNext: false }, { shown: 240, of: 240, more: false, showAll: false, autoLoad: false }],
    ["a matching roster count still leaves a next page", { loaded: 3, total: 3, all: true, hasNext: true }, { shown: 3, of: null, more: true, showAll: false, autoLoad: true }],
    ["Show all follows a cursor past a stale roster total", { loaded: 100, total: 90, all: true, hasNext: true }, { shown: 100, of: null, more: true, showAll: false, autoLoad: true }],
    ["filtered rows under 10 but more on later pages", { loaded: 3, total: 14, all: false, hasNext: true }, { shown: 3, of: 14, more: true, showAll: true, autoLoad: false }],
    ["no counts, more pages: total unknown", { loaded: 2, total: null, all: false, hasNext: true }, { shown: 2, of: null, more: true, showAll: true, autoLoad: false }],
    ["no counts, Show all pages until done", { loaded: 2, total: null, all: true, hasNext: true }, { shown: 2, of: null, more: true, showAll: false, autoLoad: true }],
    ["no counts, last page: over 10", { loaded: 12, total: null, all: false, hasNext: false }, { shown: 10, of: 12, more: true, showAll: true, autoLoad: false }],
    ["last page: the loaded rows are the total", { loaded: 12, total: 9, all: false, hasNext: false }, { shown: 10, of: 12, more: true, showAll: true, autoLoad: false }],
    ["last page: a service count above the rows never strands the footer", { loaded: 0, total: 1, all: true, hasNext: false }, { shown: 0, of: 0, more: false, showAll: false, autoLoad: false }],
    ["last page, collapsed: a stale total is dropped", { loaded: 3, total: 5, all: false, hasNext: false }, { shown: 3, of: 3, more: false, showAll: false, autoLoad: false }],
    ["more pages: counts behind the rows read as unknown", { loaded: 12, total: 9, all: false, hasNext: true }, { shown: 10, of: null, more: true, showAll: true, autoLoad: false }],
    ["phone shows the first 6", { loaded: 12, total: 12, all: false, hasNext: false, limit: PHONE_LIMIT }, { shown: 6, of: 12, more: true, showAll: true, autoLoad: false }],
    ["phone with exactly 6 has no footer", { loaded: 6, total: 6, all: false, hasNext: false, limit: PHONE_LIMIT }, { shown: 6, of: 6, more: false, showAll: false, autoLoad: false }],
    ["phone with 7 offers Show all", { loaded: 7, total: 7, all: false, hasNext: false, limit: PHONE_LIMIT }, { shown: 6, of: 7, more: true, showAll: true, autoLoad: false }],
    ["desktop with exactly 10 has no footer", { loaded: 10, total: 10, all: false, hasNext: false }, { shown: 10, of: 10, more: false, showAll: false, autoLoad: false }],
    ["phone Show all shows every row", { loaded: 12, total: 12, all: true, hasNext: false, limit: PHONE_LIMIT }, { shown: 12, of: 12, more: false, showAll: false, autoLoad: false }],
  ])("%s", (_, input, want) => {
    expect(footer(input)).toEqual({ ...want, manualLoad: false, cursorStopped: false });
  });
});

it.each([
  ["tenth automatic fetch", { pageCount: 10 }, true, false, false],
  ["automatic limit reached", { pageCount: 11 }, false, true, false],
  ["manual load past a stale roster total", { pageCount: 11, loaded: 100, total: 90 }, false, true, false],
  ["fetch failed", { fetchError: true }, false, true, false],
  ["cursor repeated", { hasNext: false, moreExpected: true }, false, false, true],
] as const)("pagination controls: %s", (_, input, autoLoad, manualLoad, cursorStopped) => {
  const defaults: Parameters<typeof footer>[0] = { loaded: 1, total: null, all: true, hasNext: true };
  expect(footer({ ...defaults, ...input }))
    .toMatchObject({ autoLoad, manualLoad, cursorStopped });
});

describe("siteParts", () => {
  it.each([
    ["https://forum.example-leaks.test/t/mia.vale.x", { host: "forum.example-leaks.test", path: "/t/mia.vale.x" }],
    ["https://www.example-leaks.test/", { host: "example-leaks.test", path: "" }],
    ["https://example-leaks.test/a/?p=2", { host: "example-leaks.test", path: "/a/?p=2" }],
    ["not a url", { host: "fallback.test", path: "" }],
  ])("%s", (url, want) => {
    expect(siteParts(url, "fallback.test")).toEqual(want);
  });
});

describe("firstSeen", () => {
  it.each([
    ["2026-11-27T04:00:00Z", "UTC", "Today"],
    ["2026-11-26T04:00:00Z", "UTC", "Yesterday"],
    ["2026-11-15T04:00:00Z", "UTC", "15 Nov"],
    ["2026-11-26T20:00:00Z", "Asia/Tokyo", "Today"],
  ])("%s in %s → %s", (iso, tz, want) => {
    expect(firstSeen(iso, NOW, tz)).toBe(want);
  });
});

describe("lastChecked", () => {
  it.each([
    [byId("lk_0003"), { text: "Not probed", probed: false }],
    [byId("lk_0004"), { text: "Not yet", probed: false }],
    [byId("lk_0001"), { text: "04:01", probed: true }],
    [{ pill: "gone", last_probe_at: "2026-11-20T09:00:00Z" }, { text: "20 Nov 09:00", probed: true }],
    [{ pill: "gone", last_probe_at: null }, { text: "Not yet", probed: false }],
  ] as [Pick<Leak, "pill" | "last_probe_at">, unknown][])("%j", (leak, want) => {
    expect(lastChecked(leak, NOW, "UTC")).toEqual(want);
  });
});

it.each<[LeakViewMode, boolean, number, boolean, LeakViewMode[], LeakViewMode]>([
  ["mega", true, 1, false, ["list", "google", "mega"], "mega"],
  ["mega", false, 0, true, ["list", "mega"], "mega"],
  ["mega", true, 0, false, ["list", "google", "mega"], "mega"],
  ["mega", false, 0, false, ["list", "mega"], "mega"],
  ["google", false, 1, false, ["list", "mega"], "list"],
  ["list", true, 0, false, ["list", "google"], "list"],
])("picks tabs and view for %s, previews %s, Mega count %s, more %s", (asked, previews, megaCount, more, tabs, view) => {
  expect(leakTabs({ previews, megaCount, more, asked })).toEqual({ tabs, view });
});
