import { describe, expect, it } from "vitest";

import type { FanvueTrackingLink } from "@/lib/fanvueReads";

import { fanvueListView, rangeValid, type ListAction } from "./fanvueListView";
import { conversion, earnedTotal, selectLinks, TRACK_INITIAL, type TrackView } from "./trackingLinksView";

const link = (id: number, created_at: string | null, clicks: number, subscribers: number, earnings_cents: number | null): FanvueTrackingLink =>
  ({ id, name: `L${id}`, url: null, clicks, subscribers, created_at, earnings_cents, source: "fanvue" });

const LINKS = [
  link(1, "2026-10-26T12:00:00Z", 90, 7, 3800),
  link(2, "2026-11-10T12:00:00Z", 30, 9, null),
  link(3, null, 200, 1, 9000),
  link(4, "2026-09-16T12:00:00Z", 60, 9, 2600),
];

const run = (actions: ListAction<TrackView>[]) => actions.reduce(fanvueListView<TrackView>, TRACK_INITIAL);
const ids = (v: TrackView) => selectLinks(LINKS, v).map((l) => l.id);

describe("trackingLinksView", () => {
  it.each<[string, ListAction<TrackView>[], Partial<TrackView>, boolean]>([
    ["initial", [], { sort: "newest", range: null }, true],
    ["sort", [{ type: "setSort", sort: "clicks" }], { sort: "clicks" }, true],
    ["valid range", [{ type: "setRange", range: { from: "2026-10-01", to: "2026-10-31" } }], { range: { from: "2026-10-01", to: "2026-10-31" } }, true],
    ["partial range is refused", [{ type: "setRange", range: { from: "2026-10-01", to: "" } }], {}, false],
    ["reversed range is refused", [{ type: "setRange", range: { from: "2026-10-31", to: "2026-10-01" } }], {}, false],
    ["over a year is refused", [{ type: "setRange", range: { from: "2024-10-01", to: "2026-10-01" } }], {}, false],
    ["clearing a refused range reads again", [{ type: "setRange", range: { from: "2026-10-31", to: "2026-10-01" } }, { type: "setRange", range: null }], { range: null }, true],
    ["reset", [{ type: "setSort", sort: "earnings" }, { type: "reset", to: TRACK_INITIAL }], { sort: "newest" }, true],
  ])("%s", (_, actions, want, reads) => {
    const v = run(actions);
    expect(v).toMatchObject({ ...want, cursor: null });
    expect(rangeValid(v.range)).toBe(reads);
  });

  it.each<[TrackView["sort"], number[]]>([
    ["newest", [2, 1, 4, 3]],
    ["clicks", [3, 1, 4, 2]],
    ["subscribers", [2, 4, 1, 3]],
    ["earnings", [3, 1, 4, 2]],
  ])("sort %s orders the links, ties newest first", (sort, want) => {
    expect(ids({ ...TRACK_INITIAL, sort })).toEqual(want);
  });

  it("a range keeps links created on its days and drops undated ones", () => {
    expect(ids({ ...TRACK_INITIAL, range: { from: "2026-10-26", to: "2026-11-10" } })).toEqual([2, 1]);
    expect(ids({ ...TRACK_INITIAL, range: { from: "2026-12-01", to: "2026-12-31" } })).toEqual([]);
  });

  it("earnings sort puts links without earnings after a real $0, whatever their age", () => {
    const zeroOld = link(5, "2026-09-01T12:00:00Z", 1, 1, 0);
    const noneNew = link(6, "2026-11-20T12:00:00Z", 1, 1, null);
    expect(selectLinks([noneNew, zeroOld], { ...TRACK_INITIAL, sort: "earnings" }).map((l) => l.id)).toEqual([5, 6]);
  });

  it.each<[string, (number | null)[], number | null]>([
    ["all known sum", [3800, 0, 2600], 6400],
    ["one unknown makes the total unknown", [3800, null], null],
    ["all unknown is unknown, not $0", [null, null], null],
    ["no links sum to zero", [], 0],
  ])("earned total: %s", (_name, cents, want) => {
    expect(earnedTotal(cents.map((c, i) => link(i, null, 0, 0, c)))).toBe(want);
  });

  it("conversion is subscribers per click, none without clicks", () => {
    expect(conversion({ clicks: 90, subscribers: 9 })).toBeCloseTo(0.1);
    expect(conversion({ clicks: 0, subscribers: 3 })).toBeNull();
  });
});
