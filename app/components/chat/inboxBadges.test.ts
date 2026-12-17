import { describe, expect, it } from "vitest";

import type { RosterCount } from "@/hooks/useRosterCounts";
import type { FreshnessValues } from "@/lib/creatorFreshness";
import type { InboxModel } from "@/lib/splitInbox";
import { badgeSource, inboxPicks, oweTotal, pendingIn } from "./inboxBadges";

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
  it.each<[string, string[], Record<string, number>, Record<string, Slot>, number | null]>([
    ["All inboxes: the slot's amber, else the route's DB count", ["a", "b"], {}, slots, 9],
    ["Inbox 2 picked on a: only its group", ["a"], { a: 2 }, slots, 2],
    ["picked a + whole b", ["a", "b"], { a: 1 }, slots, 7],
    ["no slots: the route", ["a"], {}, {}, 6],
    ["a Creator with nothing known: null", ["a", "c"], {}, slots, null],
    ["no Creators: null", [], {}, slots, null],
  ])("%s", (_name, creators, picks, s, want) => {
    expect(oweTotal(creators, picks, (aid) => s[aid], counts)).toBe(want);
  });
});
