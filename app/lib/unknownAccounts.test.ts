import { afterEach, describe, expect, it } from "vitest";

import {
  directIds, initialUnknown, markDirect, markUnknown, noteRoster, resetUnknownAccounts, rosterKey, seenNow, unknownIds, unknownReducer,
  type Action, type RosterRow, type UnknownState,
} from "./unknownAccounts";

const run = (actions: Action[], from: UnknownState = initialUnknown) => actions.reduce(unknownReducer, from);
const roster = (principal: string, at: number): Action => ({ type: "roster", principal, roster: String(at) });
const unknown = (id: string, revision: number): Action => ({ type: "unknown", id, seen: { revision } });

describe("unknownReducer", () => {
  it.each<[string, Action[], string[]]>([
    ["marked under the current roster", [roster("u1", 5), unknown("a", 1)], ["a"]],
    ["marked before any roster", [unknown("a", 0)], ["a"]],
    ["roster refetch clears", [roster("u1", 5), unknown("a", 1), roster("u1", 9)], []],
    ["principal change clears", [roster("u1", 5), unknown("a", 1), roster("u2", 5)], []],
    ["same roster again keeps", [roster("u1", 5), unknown("a", 1), roster("u1", 5)], ["a"]],
    ["404 asked under an older roster ignored", [roster("u1", 5), roster("u1", 9), unknown("a", 1)], []],
    ["404 asked under another principal ignored", [roster("u1", 5), roster("u2", 5), unknown("a", 1)], []],
    ["two Creators", [roster("u1", 5), unknown("a", 1), unknown("b", 1)], ["a", "b"]],
  ])("%s", (_name, actions, want) => {
    expect([...run(actions).ids].sort()).toEqual(want);
  });

  const direct: Action = { type: "direct", id: "a", seen: { revision: 1 } };
  it.each<[string, Action[], string[]]>([
    ["current roster", [roster("u1", 5), direct], ["a"]],
    ["same roster", [roster("u1", 5), direct, roster("u1", 5)], ["a"]],
    ["roster change clears", [roster("u1", 5), direct, roster("u1", 9)], []],
    ["principal change clears", [roster("u1", 5), direct, roster("u2", 5)], []],
    ["stale roster ignored", [roster("u1", 5), roster("u1", 9), direct], []],
    ["stale principal ignored", [roster("u1", 5), roster("u2", 5), direct], []],
  ])("direct reads: %s", (_name, actions, want) => {
    const state = run(actions);
    expect([...state.directIds]).toEqual(want);
    expect([...state.ids]).toEqual([]);
  });

  it("no-op actions keep the same state object", () => {
    const s = run([roster("u1", 5), unknown("a", 1)]);
    expect(unknownReducer(s, roster("u1", 5))).toBe(s);
    expect(unknownReducer(s, unknown("a", 1))).toBe(s);
    expect(unknownReducer(s, unknown("b", 0))).toBe(s);
  });
});

describe("unknown accounts store", () => {
  afterEach(resetUnknownAccounts);

  it.each([
    ["unknown", markUnknown, unknownIds],
    ["direct", markDirect, directIds],
  ])("ignores a stale %s mark after the roster cycles", (_kind, mark, ids) => {
    noteRoster("u1", "1");
    const seen = seenNow();
    noteRoster("u1", "2");
    noteRoster("u1", "1");
    mark("a", seen);
    expect(ids().has("a")).toBe(false);
  });

  it("reset clears direct reads", () => {
    noteRoster("u1", "1");
    markDirect("a", seenNow());
    expect(directIds().has("a")).toBe(true);
    resetUnknownAccounts();
    expect(directIds().has("a")).toBe(false);
  });

  it("seenNow captures only the current revision", () => {
    const { revision } = seenNow();
    noteRoster("u1", "1");
    expect(seenNow()).toEqual({ revision: revision + 1 });
  });

  it("a mark taken with seenNow holds until the roster changes", () => {
    noteRoster("u1", "1");
    markUnknown("a", seenNow());
    expect(unknownIds().has("a")).toBe(true);
    noteRoster("u1", "2");
    expect(unknownIds().has("a")).toBe(false);
  });
});

describe("rosterKey", () => {
  const dead: RosterRow = { id: "a", has_session: true, session_dead_at: "2026-11-27T10:00:00Z", is_active: true };
  const live: RosterRow = { id: "b", has_session: true, session_dead_at: null, is_active: true };
  it.each<[string, RosterRow[], RosterRow[], boolean]>([
    ["same rows refetched keep the key", [dead, live], [{ ...dead }, { ...live }], true],
    ["row order does not matter", [dead, live], [live, dead], true],
    ["reconnect changes it", [dead, live], [{ ...dead, session_dead_at: null }, live], false],
    ["session gained changes it", [{ ...live, has_session: false }], [live], false],
    ["reactivated changes it", [{ ...live, is_active: false }], [live], false],
    ["Creator added changes it", [live], [live, dead], false],
  ])("%s", (_n, before, after, same) => {
    expect(rosterKey(before) === rosterKey(after)).toBe(same);
  });

  it("a mark survives a refetch of the same roster", () => {
    noteRoster("u1", rosterKey([dead, live]));
    markUnknown("a", seenNow());
    noteRoster("u1", rosterKey([{ ...live }, { ...dead }]));
    expect(unknownIds().has("a")).toBe(true);
  });

  it("a Creator becoming a watcher invalidates marks", () => {
    const watcher = { ...live, role: "watcher" } as const;
    noteRoster("u1", rosterKey([live]));
    const seen = seenNow();
    markUnknown(live.id, seen);
    noteRoster("u1", rosterKey([watcher]));
    expect(seenNow().revision).toBe(seen.revision + 1);
    expect(unknownIds().has(live.id)).toBe(false);
  });
});
