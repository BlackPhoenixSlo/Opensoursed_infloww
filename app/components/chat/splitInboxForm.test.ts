import type { Scope } from "@/contexts/ScopeContext";
import { describe, expect, it } from "vitest";

import type { SplitInboxConfig, SplitInboxEdits } from "@/lib/splitInbox";
import {
  buildEdits, fanGroupOf, initialForm, isMoved, lockedChatters, movedFans, shownGroupCount,
  splitInboxFormReducer, widestGroupCount, type Action,
} from "./splitInboxForm";

const ONE = new Map<string, SplitInboxConfig>([
  ["a", { group_count: 3, assignments: { "11": 2, "13": 1 }, chatter_groups: { c1: 1, c2: 3 } }],
]);
const TWO = new Map<string, SplitInboxConfig>([
  ["a", { group_count: 2, assignments: { f1: 2 }, chatter_groups: { c1: 1, c2: 2 } }],
  ["b", { group_count: 3, assignments: { f9: 3 }, chatter_groups: { c1: 1, c2: 3, c3: 4 } }],
]);
const run = (actions: Action[]) => actions.reduce(splitInboxFormReducer, initialForm);

describe("buildEdits", () => {
  it.each<[string, Action[], string[], Omit<SplitInboxEdits, "account_ids"> | null, Scope["kind"]?]>([
    ["untouched: nothing to save", [], ["a"], null],
    ["count only", [{ type: "count", n: 2 }], ["a"], { group_count: 2 }],
    ["several Creators: the save also sets the default for new ones", [{ type: "count", n: 2 }], ["a", "b"],
      { group_count: 2, as_default: true }, "all"],
    ["All Models with one Creator saves the default", [{ type: "count", n: 2 }], ["a"],
      { group_count: 2, as_default: true }, "all"],
    ["removing locks sends them as unbinds", [
      { type: "unbindChatter", chatterId: "c3" }, { type: "unbindChatter", chatterId: "c1" },
    ], ["a"], { chatter_groups: { c3: null, c1: null } }],
    ["removing the same lock twice sends it once", [
      { type: "unbindChatter", chatterId: "c1" }, { type: "unbindChatter", chatterId: "c1" },
    ], ["a"], { chatter_groups: { c1: null } }],
    ["a lock removed in All Models goes to every Creator", [{ type: "unbindChatter", chatterId: "c1" }], ["a", "b"],
      { chatter_groups: { c1: null }, as_default: true }, "all"],
    ["one Creator: fan moves ride along", [{ type: "moveFan", fanId: "12", group: 3 }], ["a"],
      { assignments: { "12": 3 } }],
    ["a move back home is sent as null", [{ type: "moveFan", fanId: "11", group: null }], ["a"],
      { assignments: { "11": null } }],
    ["tapping a stored fan's default inbox unpins it", [{ type: "moveFan", fanId: "11", group: 3 }], ["a"],
      { assignments: { "11": null } }],
    ["tapping an unpinned fan's default inbox sends nothing", [{ type: "moveFan", fanId: "12", group: 1 }], ["a"], null],
    ["tapping a fan's stored inbox sends nothing", [{ type: "moveFan", fanId: "11", group: 2 }], ["a"], null],
    ["the default is judged at the saved count: a tap on today's default pins once the count changes", [
      { type: "moveFan", fanId: "10", group: 2 }, { type: "count", n: 4 },
    ], ["a"], { group_count: 4, assignments: { "10": 2 } }],
    ["a tap that becomes the default at the saved count unpins", [
      { type: "moveFan", fanId: "11", group: 2 }, { type: "count", n: 2 },
    ], ["a"], { group_count: 2, assignments: { "11": null } }],
    ["reset nulls every stored move and drops pending ones", [
      { type: "moveFan", fanId: "12", group: 3 }, { type: "resetFans", stored: ["11", "13"] },
    ], ["a"], { assignments: { "11": null, "13": null } }],
    ["a move after reset rides along with the nulls", [
      { type: "resetFans", stored: ["11"] }, { type: "moveFan", fanId: "12", group: 2 },
    ], ["a"], { assignments: { "11": null, "12": 2 } }],
    ["several Creators: fan moves never sent, so nothing to save", [{ type: "moveFan", fanId: "12", group: 3 }],
      ["a", "b"], null, "all"],
    ["All Models with one Creator ignores fan moves", [{ type: "moveFan", fanId: "12", group: 3 }], ["a"],
      null, "all"],
    ["count down then up sends only the last count", [{ type: "count", n: 1 }, { type: "count", n: 3 }], ["a"],
      { group_count: 3 }],
    ["a fan move above a lowered count is not sent; nulls are", [
      { type: "count", n: 4 }, { type: "moveFan", fanId: "11", group: 4 }, { type: "moveFan", fanId: "12", group: 2 },
      { type: "moveFan", fanId: "13", group: null }, { type: "count", n: 3 },
    ], ["a"], { group_count: 3, assignments: { "12": 2, "13": null } }],
  ])("%s", (_name, actions, ids, want, scope = "model") => {
    expect(buildEdits(run(actions), ids, scope, ONE.get("a"))).toEqual(want && { account_ids: ids, ...want });
  });
});

describe("shownGroupCount / widestGroupCount", () => {
  const counts = (...ns: number[]) => new Map(ns.map((n, i) => [String(i), { group_count: n, assignments: {} }]));
  it.each<[string, Action[], Map<string, SplitInboxConfig>, number | null, number]>([
    ["one Creator: its count", [], ONE, 3, 3],
    ["every Creator agrees", [], counts(3, 3), 3, 3],
    ["they differ: Mixed, widest is the largest", [], counts(2, 4, 1), null, 4],
    ["none", [], counts(), 1, 1],
    ["a picked count overrides", [{ type: "count", n: 1 }], counts(2, 4), 1, 1],
  ])("%s", (_name, actions, stored, shown, widest) => {
    expect(shownGroupCount(run(actions), stored)).toBe(shown);
    expect(widestGroupCount(run(actions), stored)).toBe(widest);
  });
});

describe("fanGroupOf", () => {
  const a = ONE.get("a")!;
  it.each<[string, Action[], string, number]>([
    ["a stored move", [], "11", 2],
    ["no move: id mod N + 1", [], "12", 1],
    ["an edited move wins", [{ type: "moveFan", fanId: "11", group: 3 }], "11", 3],
    ["a null move goes home, over the stored move", [{ type: "moveFan", fanId: "11", group: null }], "11", 3],
    ["reset sends a stored move home", [{ type: "resetFans", stored: ["11", "13"] }], "11", 3],
    ["a move above a lowered count falls back to the mod", [{ type: "moveFan", fanId: "12", group: 3 }, { type: "count", n: 2 }],
      "12", 1],
    ["a move above a lowered count falls back to the stored move", [
      { type: "moveFan", fanId: "13", group: 3 }, { type: "count", n: 2 },
    ], "13", 1],
    ["a tap on the default at the saved count goes home", [
      { type: "moveFan", fanId: "11", group: 2 }, { type: "count", n: 2 },
    ], "11", 2],
  ])("%s", (_name, actions, fan, want) => {
    expect(fanGroupOf(run(actions), a, fan)).toBe(want);
  });
});

describe("movedFans / isMoved: the Reset count equals the moved dots", () => {
  const cfg = { group_count: 3, assignments: { "11": 2, "12": 1, "13": 3 } };
  const fans = ["10", "11", "12", "13", "14", "15"];
  it.each<[string, Action[], string[]]>([
    ["a stored pin on today's default is no move", [], ["11", "13"]],
    ["pending moves count too", [{ type: "moveFan", fanId: "14", group: 1 }], ["11", "13", "14"]],
    ["a pending tap on the default does not", [{ type: "moveFan", fanId: "14", group: 3 }], ["11", "13"]],
    ["a null move clears a stored move", [{ type: "moveFan", fanId: "11", group: null }], ["13"]],
    ["reset clears all", [{ type: "moveFan", fanId: "14", group: 1 }, { type: "resetFans", stored: ["11", "12", "13"] }], []],
    ["a lowered count drops stored moves above it; pins on the new default are no moves", [{ type: "count", n: 2 }], []],
    ["a raised count re-judges each pin against its new default", [{ type: "count", n: 5 }], ["12", "13"]],
  ])("%s", (_name, actions, want) => {
    const s = run(actions);
    expect(movedFans(s, cfg)).toEqual(want);
    expect(fans.filter((f) => isMoved(s, cfg, f))).toEqual(want);
  });
});

describe("lockedChatters", () => {
  const UNSPLIT = new Map([["a", { group_count: 1, assignments: {}, chatter_groups: { c1: 1 } }]]);
  type Want = ReturnType<typeof lockedChatters>["locks"];
  it.each<[string, Map<string, SplitInboxConfig>, Action[], Want, string[]]>([
    ["one Creator: each bind", ONE, [], [{ id: "c1", group: 1 }, { id: "c2", group: 3 }], []],
    ["a removed lock is gone", ONE, [{ type: "unbindChatter", chatterId: "c2" }], [{ id: "c1", group: 1 }], []],
    ["same group everywhere, or mixed; out-of-range binds skipped", TWO, [],
      [{ id: "c1", group: 1 }, { id: "c2", group: "mixed" }], []],
    ["an unsplit Creator locks nobody", UNSPLIT, [], [], []],
    ["no binds: empty", new Map([["a", { group_count: 2, assignments: {} }]]), [], [], []],
    ["a lowered count: a bind above it is removed on save, not shown as a lock", ONE, [{ type: "count", n: 2 }],
      [{ id: "c1", group: 1 }], ["c2"]],
    ["count lowered to 1: binds above go, inbox 1 binds lie dormant", ONE, [{ type: "count", n: 1 }], [], ["c2"]],
    ["a removed lock is not listed again as removed on save", ONE,
      [{ type: "unbindChatter", chatterId: "c2" }, { type: "count", n: 2 }], [{ id: "c1", group: 1 }], []],
    ["an unsplit Creator split again shows its dormant bind", UNSPLIT, [{ type: "count", n: 3 }], [{ id: "c1", group: 1 }], []],
    ["several Creators: the lowered count drops binds per Creator", TWO, [{ type: "count", n: 2 }],
      [{ id: "c1", group: 1 }, { id: "c2", group: 2 }], ["c2"]],
  ])("%s", (_name, stored, actions, locks, dropped) => {
    expect(lockedChatters(run(actions), stored)).toEqual({ locks, dropped });
  });
});
