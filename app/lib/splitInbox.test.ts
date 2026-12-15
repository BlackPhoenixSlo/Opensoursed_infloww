import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import {
  bundleSplitInboxes, fanInboxGroup, groupOf, inboxGate, lockedGroup, effectiveInboxScope, pickEveryModel, seedSplitInbox, splitInboxKey, type InboxSplit, type SplitInboxConfig, type SplitRead,
} from "./splitInbox";

const config = { group_count: 2, assignments: { f1: 1, f2: 2, f3: 1 } };
const FANS: [string, string][] = [["a", "f1"], ["a", "f2"], ["a", "f3"], ["b", "f1"], ["b", "f2"]];
const ok: InboxSplit = { status: "success", config };

describe("inboxGate", () => {
  it.each<[string, Record<string, number | null>, [string, InboxSplit][], {
    in: string[]; out?: string[]; pending?: string[]; failed?: string[];
  }]>([
    ["no pick serves every Fan", {}, [], { in: FANS.map(([a, f]) => `${a}:${f}`) }],
    ["the picked group only", { a: 1 }, [["a", ok]], { in: ["a:f1", "a:f3", "b:f1", "b:f2"], out: ["a:f2"] }],
    ["group 2", { a: 2 }, [["a", ok]], { in: ["a:f2", "b:f1", "b:f2"], out: ["a:f1", "a:f3"] }],
    ["both Creators picked", { a: 1, b: 2 }, [["a", ok], ["b", ok]],
      { in: ["a:f1", "a:f3", "b:f2"], out: ["a:f2", "b:f1"] }],
    ["split not read yet: held, nothing out", { a: 1 }, [], { in: ["b:f1", "b:f2"], pending: ["a"] }],
    ["split loading", { a: 1 }, [["a", { status: "pending" }]], { in: ["b:f1", "b:f2"], pending: ["a"] }],
    ["split read failed: held, Creator failed", { a: 1 }, [["a", { status: "error" }]],
      { in: ["b:f1", "b:f2"], failed: ["a"] }],
    ["pick above the count: every Fan out", { a: 3 }, [["a", ok]],
      { in: ["b:f1", "b:f2"], out: ["a:f1", "a:f2", "a:f3"] }],
    ["no group (lock conflict): every Fan out", { a: null }, [["a", ok]],
      { in: ["b:f1", "b:f2"], out: ["a:f1", "a:f2", "a:f3"] }],
  ])("%s", (_name, picks, splits, want) => {
    const gate = inboxGate(picks, new Map(splits));
    const by = (v: string) => FANS.filter(([a, f]) => gate.of(a, f) === v).map(([a, f]) => `${a}:${f}`);
    expect(by("in")).toEqual(want.in);
    expect(by("out")).toEqual(want.out ?? []);
    const held = [...(want.pending ?? []), ...(want.failed ?? [])];
    expect(by("held")).toEqual(FANS.filter(([a]) => held.includes(a)).map(([a, f]) => `${a}:${f}`));
    expect([...gate.pending]).toEqual(want.pending ?? []);
    expect([...gate.failed]).toEqual(want.failed ?? []);
  });
});

describe("groupOf", () => {
  const FAN_IDS = Array.from({ length: 60 }, (_, i) => 200000001 + i);
  const split = (group_count: number, assignments: Record<string, number> = {}) => ({ group_count, assignments });

  it("is stable for the same id and always within 1..N, and a new split spreads the Fans over every group", () => {
    for (let n = 1; n <= 9; n++) {
      for (const id of FAN_IDS) {
        const group = groupOf(id, split(n));
        expect(group).toBe(groupOf(id, split(n)));
        expect(groupOf(String(id), split(n))).toBe(group);
        expect(Number.isInteger(group) && group >= 1 && group <= n).toBe(true);
      }
    }
    expect(new Set(FAN_IDS.map((id) => groupOf(id, split(3))))).toEqual(new Set([1, 2, 3]));
  });

  it("honours an explicit assignment within range, and ignores one out of range", () => {
    const id = FAN_IDS[0];
    expect([1, 2, 3].map((g) => groupOf(id, split(3, { [String(id)]: g })))).toEqual([1, 2, 3]);
    const unassigned = groupOf(id, split(3));
    expect(groupOf(id, split(3, { [String(id)]: 4 }))).toBe(unassigned);
    expect(groupOf(id, split(3, { [String(id)]: 0 }))).toBe(unassigned);
    expect(groupOf(id, split(3, { [String(FAN_IDS[1])]: 2 }))).toBe(unassigned);
  });

  it("is the Fan id mod N plus 1, as the relay's split_inbox.group_of", () => {
    expect([9, 10, 11].map((id) => groupOf(id, split(3)))).toEqual([1, 2, 3]);
    expect(groupOf("9223372036854775807", split(3))).toBe(Number(9223372036854775807n % 3n) + 1);
    expect(groupOf("abc", split(3))).toBe(1);
    expect(groupOf("-4", split(3))).toBe(1);
  });

  it("takes a 19-digit string id's mod without losing precision", () => {
    const ids = Array.from({ length: 10 }, (_, i) => `123456789012345670${i}`);
    expect(new Set(ids.map(Number)).size).toBe(1);

    expect(new Set(ids.map((id) => groupOf(id, split(9)))).size).toBeGreaterThan(1);
    const moved = split(9, { [ids[3]]: 7 });
    expect(groupOf(ids[3], moved)).toBe(7);
    expect(ids.filter((id) => id !== ids[3]).map((id) => groupOf(id, moved)))
      .toEqual(ids.filter((id) => id !== ids[3]).map((id) => groupOf(id, split(9))));
  });
  it.each([[0], [3], [1.5]])("an out-of-range move (%s) falls back to the mod", (moved) => {
    const n = { group_count: 2, assignments: { x: moved } };
    expect(groupOf("x", n)).toBe(groupOf("x", { group_count: 2, assignments: {} }));
  });
});

describe("fanInboxGroup", () => {
  const two = { group_count: 2, assignments: { "9": 2 } };
  it("returns null unless fanId is present and group_count > 1", () => {
    expect(fanInboxGroup(null, two)).toBeNull();
    expect(fanInboxGroup(undefined, two)).toBeNull();
    expect(fanInboxGroup(9, null)).toBeNull();
    expect(fanInboxGroup(9, undefined)).toBeNull();
    expect(fanInboxGroup(9, { group_count: 1, assignments: {} })).toBeNull();
  });

  it("returns deterministic group and respects explicit assignments when split", () => {
    expect(fanInboxGroup(9, two)).toBe(2);
    expect(fanInboxGroup(10, two)).toBe(1);
    expect(fanInboxGroup(11, two)).toBe(2);
  });
});

describe("lockedGroup", () => {
  const two = { group_count: 2, assignments: {} };
  it.each<[string, typeof two | null, number | null | undefined, number | null]>([
    ["a bound chatter", two, 2, 2],
    ["an owner or unbound chatter", two, null, null],
    ["an older relay with no my_group", two, undefined, null],
    ["split not read yet", null, 2, null],
    ["an unsplit Creator", { group_count: 1, assignments: {} }, 1, null],
    ["a binding above the count", two, 3, null],
  ])("%s", (_name, config, myGroup, want) => {
    expect(lockedGroup(config, myGroup)).toBe(want);
  });
});

it("one cache key for every reader", () => {
  expect(splitInboxKey("a")).toEqual(["split-inbox", "a"]);
});

describe("effectiveInboxScope", () => {
  const b = { group_count: 3, assignments: { f1: 3, f2: 1 } };
  const c = { group_count: 1, assignments: {} };
  const loaded = (cfg: SplitInboxConfig, myGroup: number | null = null): SplitRead =>
    ({ status: "success", config: cfg, myGroup });
  const none: SplitRead = { status: "pending", myGroup: null };
  it("reports pending and failed Creators while filtering a picked group", () => {
    const scope = effectiveInboxScope(
      new Map([["a", loaded(config)], ["b", none], ["c", { status: "error", myGroup: null }]]), { a: 1, b: 1, c: 1 });
    expect([...scope.pending]).toEqual(["b"]);
    expect([...scope.failed]).toEqual(["c"]);
    expect(scope.of?.("b", "f1")).toBe(false);
    expect(scope.of?.("c", "f1")).toBe(false);
  });

  it.each<[string, [string, SplitRead][], Record<string, number>, {
    count?: number; locked?: boolean; group: number | null; custom?: boolean; in: string[] | "no filter";
    allLoaded?: boolean; invalid?: Record<string, number>;
  }]>([
    ["no Creators", [], {}, { count: 1, group: null, in: "no filter" }],
    ["one Creator, no pick", [["a", loaded(config)]], {}, { count: 2, group: null, in: "no filter" }],
    ["one Creator, group 2: rows of a Creator outside the scope are out", [["a", loaded(config)]], { a: 2 },
      { count: 2, group: 2, in: ["a:f2"] }],
    ["one Creator locked", [["a", loaded(config, 1)]], {}, { count: 2, locked: true, group: 1, in: ["a:f1", "a:f3"] }],
    ["a lock wins over the Creator's pick", [["a", loaded(config, 1)]], { a: 2 },
      { count: 2, locked: true, group: 1, in: ["a:f1", "a:f3"] }],
    ["count is the smallest split one", [["a", loaded(config)], ["b", loaded(b)]], {}, { count: 2, group: null, in: "no filter" }],
    ["one Creator picked: Custom, the other shows whole", [["a", loaded(config)], ["b", loaded(b)]], { a: 1 },
      { count: 2, group: null, custom: true, in: ["a:f1", "a:f3", "b:f1", "b:f2"] }],
    ["every Creator on Inbox 1", [["a", loaded(config)], ["b", loaded(b)]], { a: 1, b: 1 },
      { count: 2, group: 1, in: ["a:f1", "a:f3", "b:f2"] }],
    ["each Creator its own group: Custom", [["a", loaded(config)], ["b", loaded(b)]], { a: 1, b: 3 },
      { count: 2, group: null, custom: true, in: ["a:f1", "a:f3", "b:f1"] }],
    ["a pick above one Creator's count is stale there only", [["a", loaded(config)], ["b", loaded(b)]], { a: 3, b: 3 },
      { count: 2, group: null, custom: true, in: ["a:f1", "a:f2", "a:f3", "b:f1"], invalid: { a: 3 } }],
    ["a Creator not loaded: none of its Fans while picked", [["a", loaded(config)], ["b", none]], { a: 1, b: 1 },
      { count: 2, group: 1, in: ["a:f1", "a:f3"], allLoaded: false }],
    ["a Creator not loaded, no pick: no filter", [["a", loaded(config)], ["b", none]], {},
      { count: 2, group: null, in: "no filter", allLoaded: false }],
    ["an unsplit Creator's pick neither filters nor labels, and is cleared", [["a", loaded(config)], ["c", loaded(c)]],
      { a: 2, c: 1 }, { count: 2, group: 2, in: ["a:f2"], invalid: { c: 1 } }],
    ["an unsplit Creator's pick alone: no filter", [["a", loaded(config)], ["c", loaded(c)]], { c: 1 },
      { count: 2, group: null, in: "no filter", invalid: { c: 1 } }],
    ["same lock everywhere: locked", [["a", loaded(config, 2)], ["b", loaded(b, 2)]], {},
      { count: 2, locked: true, group: 2, in: ["a:f2"] }],
    ["different locks: locked, Custom", [["a", loaded(config, 1)], ["b", loaded(b, 2)]], {},
      { count: 2, locked: true, group: null, custom: true, in: ["a:f1", "a:f3"] }],
    ["one Creator locked, other picked: each by its own; the lock does not cap the other's count",
      [["a", loaded(config, 2)], ["b", loaded(b)]], { b: 1 },
      { count: 3, group: null, custom: true, in: ["a:f2", "b:f2"] }],
  ])("%s", (_name, splits, stored, want) => {
    const scope = effectiveInboxScope(new Map(splits), stored);
    expect(scope.groupCount).toBe(want.count ?? 1);
    expect(scope.locked).toBe(want.locked ?? false);
    expect(scope.group).toBe(want.group);
    expect(scope.custom).toBe(want.custom ?? false);
    expect(scope.allLoaded).toBe(want.allLoaded ?? true);
    expect(scope.invalid).toEqual(want.invalid ?? {});
    if (want.in === "no filter") expect(scope.of).toBeNull();
    else expect(FANS.filter(([a, f]) => scope.of!(a, f)).map(([a, f]) => `${a}:${f}`)).toEqual(want.in);
  });

  it("lists every Creator with its own count, pick and lock, and keys the picks", () => {
    const scope = effectiveInboxScope(new Map([["a", loaded(config, 2)], ["b", loaded(b)], ["c", none]]), { b: 3, c: 1 });
    expect(scope.models).toEqual([
      { accountId: "a", groupCount: 2, pick: 2, locked: true, failed: false },
      { accountId: "b", groupCount: 3, pick: 3, locked: false, failed: false },
      { accountId: "c", groupCount: null, pick: 1, locked: false, failed: false },
    ]);
    expect(scope.pickKey).toBe("a:2,b:3,c:1");
  });
});

describe("pickEveryModel", () => {
  const m = (accountId: string, groupCount: number | null, locked = false) => ({ accountId, groupCount, pick: null, locked, failed: false });
  const models = [m("a", 3), m("b", 1), m("c", 3, true), m("d", null)];
  it.each<[string, number | null, Record<string, number | null>]>([
    ["Inbox 2 on every Creator that has one; others back to All; locked untouched", 2, { a: 2, b: null, d: 2 }],
    ["Inbox 1 skips an unsplit Creator", 1, { a: 1, b: null, d: 1 }],
    ["All clears every unlocked Creator", null, { a: null, b: null, d: null }],
  ])("%s", (_name, group, want) => {
    const picks = pickEveryModel(models, group);
    expect(picks).toEqual(want);
    const splits = new Map<string, SplitRead>(models.flatMap((x) => x.groupCount == null ? [] : [[x.accountId,
      { status: "success", config: { group_count: x.groupCount, assignments: {} }, myGroup: null } as SplitRead]]));
    const kept = Object.fromEntries(Object.entries(picks).flatMap(([k, g]) => g == null || !splits.has(k) ? [] : [[k, g]]));
    expect(effectiveInboxScope(splits, kept).invalid).toEqual({});
  });
});

describe("seedSplitInbox", () => {
  const body = (n: number) => ({ account_id: "a", config: { group_count: n, assignments: {} }, my_group: null });
  it.each<[string, (qc: QueryClient) => unknown, number]>([
    ["absent: seeded", () => {}, 2],
    ["older entry kept", (qc) => qc.setQueryData(splitInboxKey("a"), body(4), { updatedAt: Date.now() - 600_000 }), 4],
    ["fresher entry kept", (qc) => qc.setQueryData(splitInboxKey("a"), body(4), { updatedAt: Date.now() + 60_000 }), 4],
    ["invalidated entry kept for its refetch", (qc) => {
      qc.setQueryData(splitInboxKey("a"), body(4));
      return qc.invalidateQueries({ queryKey: splitInboxKey("a") });
    }, 4],
  ])("%s", async (_n, prior, want) => {
    const qc = new QueryClient();
    await prior(qc);
    seedSplitInbox(qc, "a", body(2));
    expect(qc.getQueryData<{ config: { group_count: number } }>(splitInboxKey("a"))?.config.group_count).toBe(want);
  });
});

describe("bundleSplitInboxes", () => {
  const cfg = (aid: string, n: number) => ({ account_id: aid, config: { group_count: n, assignments: {} } });
  it.each<[string, unknown, unknown[]]>([
    ["ok answers by Creator", { answers: [
      { accountId: "10", read: "splitInbox", body: cfg("10", 2) },
      { accountId: "10", read: "chats", body: { list: [] } },
      { accountId: "11", read: "splitInbox", body: cfg("11", 1) },
    ] }, [cfg("10", 2), cfg("11", 1)]],
    ["error answers are not seeded", { answers: [
      { accountId: "10", read: "splitInbox", status: 504, detail: { upstream_status: "bundle_deadline" } },
      { accountId: "11", read: "splitInbox", status: 500, body: cfg("11", 2) },
      { accountId: "12", read: "*", status: 404, detail: "Bundle does not include this Creator" },
    ] }, []],
    ["envelope and body name different Creators → nothing", { answers: [
      { accountId: "10", read: "splitInbox", body: cfg("11", 2) },
      { accountId: "12", read: "splitInbox", body: { config: { group_count: 2, assignments: {} } } },
    ] }, []],
    ["config missing or not an object → nothing", { answers: [
      { accountId: "10", read: "splitInbox", body: { account_id: "10" } },
      { accountId: "11", read: "splitInbox", body: { account_id: "11", config: 2 } },
      { accountId: "12", read: "splitInbox", body: { account_id: "12", config: null } },
    ] }, []],
    ["no body or no Creator → nothing", { answers: [
      { accountId: "10", read: "splitInbox" }, { accountId: null, read: "splitInbox", body: {} },
    ] }, []],
    ["junk", null, []],
  ])("%s", (_n, body, want) => {
    expect(bundleSplitInboxes(body)).toEqual(want);
  });
});
