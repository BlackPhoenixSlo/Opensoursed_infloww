import { describe, expect, it } from "vitest";

import type { RosterCount, TabKey } from "@/hooks/useRosterCounts";
import { platformHonours } from "@/lib/chatFilters";
import type { FreshnessValues } from "@/lib/creatorFreshness";
import type { InboxModel } from "@/lib/splitInbox";
import { badgeSource, inboxPicks, oweTotal, tabTotals, pendingIn } from "./inboxBadges";

type Slot = FreshnessValues["unread_total"];
const slot = (n: number, amber: number | null): Slot => ({ n, at: 1, v: 1, grey: null, amber, amber_at: 1 });
const model = (accountId: string, groupCount: number | null, pick: number | null): InboxModel =>
  ({ accountId, groupCount, pick, locked: false, failed: false });
const count = (unread: number, owe: number, groups?: RosterCount["groups"]): RosterCount =>
  ({ unread, owe_reply: owe, ...(groups ? { groups } : {}) });

describe("inboxPicks", () => {
  it.each<[string, InboxModel[], Record<string, number>]>([
    ["no pick: none", [model("a", 2, null)], {}],
    ["a pick on a split Creator", [model("a", 2, 2)], { a: 2 }],
    ["one group: not a split", [model("a", 1, 1)], {}],
    ["config not loaded: not counted as split", [model("a", null, 2)], {}],
    ["mixed", [model("a", 2, 1), model("b", 3, null)], { a: 1 }],
  ])("%s", (_name, models, want) => {
    expect(inboxPicks(models)).toEqual(want);
  });
});

describe("badgeSource", () => {
  const whole = count(5, 7, { "1": { unread: 3, owe_reply: 4 }, "2": { unread: 2, owe_reply: 3 } });
  it.each<[string, Slot, RosterCount | undefined, number | undefined, ReturnType<typeof badgeSource>]>([
    ["All inboxes: the SSE slot and whole count", slot(5, 7), whole, undefined, { slot: slot(5, 7), count: whole, picked: false }],
    ["Inbox 2 picked: the whole-inbox slot is dropped", slot(5, 7), whole, 2, { slot: undefined, count: { unread: 2, owe_reply: 3 }, picked: true }],
    ["picked group missing from the route: no count yet", slot(5, 7), count(5, 7), 2, { slot: undefined, count: undefined, picked: true }],
    ["picked, no route row", slot(5, 7), undefined, 1, { slot: undefined, count: undefined, picked: true }],
  ])("%s", (_name, s, c, pick, want) => {
    expect(badgeSource(s, c, pick)).toEqual(want);
  });
});

describe("pendingIn", () => {
  const fans = { "10": 5, "11": 9, "12": 20 };
  it.each<[string, number, ((f: string) => boolean) | null, number]>([
    ["no filter: every bump after since", 6, null, 2],
    ["only fans in the picked inbox", 0, (f) => f !== "11", 2],
    ["none in the inbox", 0, () => false, 0],
  ])("%s", (_name, since, keep, want) => {
    expect(pendingIn(fans, since, keep)).toBe(want);
  });
  it("no bumps: 0", () => expect(pendingIn(undefined, 0, null)).toBe(0));
});

describe("oweTotal", () => {
  const counts: Record<string, RosterCount> = {
    a: count(0, 6, { "1": { unread: 0, owe_reply: 4 }, "2": { unread: 0, owe_reply: 2 } }),
    b: count(0, 3),
  };
  const slots: Record<string, Slot> = { a: slot(0, 6), b: slot(0, null) };
  it.each<[string, string[], Record<string, number>, Record<string, Slot>, number]>([
    ["All inboxes: the slot's amber, else the route's DB count", ["a", "b"], {}, slots, 9],
    ["Inbox 2 picked on a: only its group", ["a"], { a: 2 }, slots, 2],
    ["picked a + whole b", ["a", "b"], { a: 1 }, slots, 7],
    ["no slots: the route", ["a"], {}, {}, 6],
    ["a Creator with nothing known: only it falls back to the loaded rows", ["a", "c"], {}, slots, 106],
    ["a picked group nobody counted falls back", ["a", "b"], { a: 9 }, slots, 103],
    ["no Creators: 0", [], {}, slots, 0],
  ])("%s", (_name, creators, picks, s, want) => {
    expect(oweTotal(creators, picks, (aid) => s[aid], counts, (ids) => 100 * ids.size)).toBe(want);
  });
});

describe("tabTotals", () => {
  const t = (n: number) => ({ priority: n, who_tipped: 0, pinned: 0, unread_tips: 0 });
  const counts: Record<string, RosterCount> = {
    a: { ...count(0, 0), tabs: t(6), groups: { "1": { unread: 0, owe_reply: 0, tabs: t(4) }, "2": { unread: 0, owe_reply: 0, tabs: t(2) } } },
    b: { ...count(0, 0), tabs: t(3) },
    old: count(0, 0),
  };
  const rows = (ids: ReadonlySet<string> | null) => (ids ? 100 * ids.size : 1000);
  it.each<[string, string[], Record<string, number>, string | null, boolean, number | undefined]>([
    ["All inboxes, tab not open", ["a", "b"], {}, "all", true, 9],
    ["Inbox 2 picked on a", ["a", "b"], { a: 2 }, null, false, 5],
    ["open and read to its end: its own rows", ["a", "b"], {}, "priority", true, 1000],
    ["open with more to load: the same count as before the tap", ["a", "b"], {}, "priority", false, 9],
    ["open: only a Creator without counts takes its loaded rows", ["a", "old"], {}, "priority", false, 106],
    ["closed: a Creator without counts adds nothing", ["a", "old"], {}, null, false, 6],
    ["nobody counted: no number", ["old"], {}, null, false, undefined],
  ])("%s", (_name, creators, picks, open, whole, want) => {
    expect(tabTotals(creators, picks, counts, open, whole, rows, () => true).priority).toBe(want);
  });

  it.each<[string, string[], Record<string, number>, string | null, boolean, TabKey[] | undefined]>([
    ["no Creator short: no marker", ["b"], {}, null, false, undefined],
    ["one short Creator marks the sum", ["cut", "b"], {}, null, false, ["priority", "who_tipped", "pinned", "unread_tips"]],
    ["its picked inbox is short too", ["cut"], { cut: 1 }, null, false, ["priority", "who_tipped", "pinned", "unread_tips"]],
    ["the open tab with more to load stays short", ["cut"], {}, "priority", false, ["priority", "who_tipped", "pinned", "unread_tips"]],
    ["the open tab read to its end is exact", ["cut", "b"], {}, "priority", true, ["who_tipped", "pinned", "unread_tips"]],
  ])("short: %s", (_name, creators, picks, open, whole, want) => {
    const cut = { ...counts, cut: { ...counts.a, tabs_short: true } };
    expect(tabTotals(creators, picks, cut, open, whole, rows, () => true).short).toEqual(want);
  });
  it("a short Creator the tapped list skips marks nothing", () => {
    const cut = { of: counts.a, fansly: { ...counts.b, tabs_short: true } };
    expect(tabTotals(["of", "fansly"], {}, cut, null, false, rows, (aid) => aid === "of").short).toBeUndefined();
  });

  const mixed: Record<string, RosterCount> = {
    of: { ...count(0, 0), tabs: { priority: 6, who_tipped: 5, pinned: 4, unread_tips: 3 } },
    fansly: { ...count(0, 0), tabs: { priority: 30, who_tipped: 20, pinned: 10, unread_tips: 40 } },
  };
  const honours = (aid: string, tab: TabKey) => platformHonours(aid.startsWith("of") ? "onlyfans" : "fansly", tab, null);
  it("counts only the Creators the tapped list reads", () => {
    expect(tabTotals(["of", "fansly"], {}, mixed, null, false, rows, honours)).toEqual(mixed.of.tabs);
  });
  it("a Creator the open list skips adds no loaded rows when it has no counts", () => {
    expect(tabTotals(["of", "fanslyUncounted"], {}, mixed, "priority", false, rows, honours).priority).toBe(6);
  });
});
