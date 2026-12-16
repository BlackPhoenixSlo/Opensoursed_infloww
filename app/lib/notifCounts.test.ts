import { describe, expect, it } from "vitest";

import { countsAfter, parseNotifCounts, readRows, tabCount, type CountEvent, type NotifCounts } from "./notifCounts";

const C: NotifCounts = { all: 22, subscribed: 21, purchases: 1, tip: 0 };

describe("notifCounts", () => {
  it.each<[string, unknown, NotifCounts]>([
    ["OF's per-type body", { all: 3, tip: 1, subscribed: 2 }, { all: 3, tip: 1, subscribed: 2 }],
    ["a bare number (old cache, warm frame) is the total", 7, { all: 7 }],
    ["junk values dropped", { all: "4", tip: null, x: true, y: -1 }, { all: 4 }],
    ["nothing", undefined, {}],
  ])("parseNotifCounts — %s", (_n, raw, want) => {
    expect(parseNotifCounts(raw)).toEqual(want);
  });

  it.each<[string, CountEvent, NotifCounts]>([
    ["reading Subscriptions clears it and takes it off the total", { kind: "tabRead", id: "subscribed" },
      { all: 1, subscribed: 0, purchases: 1, tip: 0 }],
    ["reading OnlyFans (all) clears every tab", { kind: "tabRead", id: "all" },
      { all: 0, subscribed: 0, purchases: 0, tip: 0 }],
    ["reading an empty tab changes nothing", { kind: "tabRead", id: "tip" }, C],
    ["one row read takes 1 off its tab and the total", { kind: "rowRead", key: "purchases" },
      { all: 21, subscribed: 21, purchases: 0, tip: 0 }],
    ["a row of an untracked type takes 1 off the total only", { kind: "rowRead", key: null },
      { all: 21, subscribed: 21, purchases: 1, tip: 0 }],
    ["a row on an already-zero tab never goes negative", { kind: "rowRead", key: "tip" },
      { all: 21, subscribed: 21, purchases: 1, tip: 0 }],
    ["an arrival adds 1 to its tab and the total", { kind: "arrived", key: "tip" },
      { all: 23, subscribed: 21, purchases: 1, tip: 1 }],
  ])("countsAfter — %s", (_n, ev, want) => {
    expect(countsAfter(C, ev)).toEqual(want);
  });

  it("the total never goes below zero", () => {
    expect(countsAfter({ all: 0 }, { kind: "rowRead", key: null })).toEqual({ all: 0 });
  });

  it("tabCount reads the tab's own counter, OnlyFans reads all", () => {
    expect([tabCount(C, "subscribed"), tabCount(C, "all"), tabCount(C, "message")]).toEqual([21, 22, 0]);
  });

  const rows = [
    { id: 1, type: "subscribed", isRead: false },
    { id: 2, type: "tip", isRead: false },
    { id: 3, type: "subscribed", isRead: true },
  ];
  it.each<[string, Parameters<typeof readRows>[1], boolean[]]>([
    ["by id", { id: "2" }, [false, true, true]],
    ["by tab", { tab: "subscribed" }, [true, false, true]],
    ["OnlyFans: every row", { tab: "all" }, [true, true, true]],
  ])("readRows — %s", (_n, match, want) => {
    expect(readRows(rows, match).map((r) => r.isRead)).toEqual(want);
  });

  it("readRows keeps the array when nothing changes", () => {
    expect(readRows(rows, { id: 3 })).toBe(rows);
  });
});
