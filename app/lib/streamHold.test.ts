import { describe, expect, it } from "vitest";

import { INITIAL_CELLS, type Action, type CellsState } from "./cellInbox";
import { heldAccounts, holdExpiry, holdReducer, inboxReads, INITIAL_HOLD, STREAM_HOLD_MS, type HoldAction, type HoldState } from "./streamHold";

const run = (...actions: HoldAction[]) => actions.reduce(holdReducer, INITIAL_HOLD);
const ok = (...ids: string[]): HoldAction => ({ type: "read", ok: ids, failed: [] });
const bad = (...ids: string[]): HoldAction => ({ type: "read", ok: [], failed: ids });
const down = (now: number, ...ids: string[]): HoldAction => ({ type: "stream", down: new Set(ids), now });

describe("holdReducer + heldAccounts", () => {
  it.each<[string, HoldState, number, string[]]>([
    ["ok read, stream down", run(ok("a"), down(0, "a")), 1_000, ["a"]],
    ["no read, stream down", run(down(0, "a")), 1_000, []],
    ["failed read, stream down", run(bad("a"), down(0, "a")), 1_000, []],
    ["ok then failed: latest wins", run(ok("a"), bad("a"), down(0, "a")), 1_000, []],
    ["failed then ok: latest wins", run(bad("a"), ok("a"), down(0, "a")), 1_000, ["a"]],
    ["read lands while down", run(down(0, "a"), ok("a")), 1_000, ["a"]],
    ["just under the bound", run(ok("a"), down(0, "a")), STREAM_HOLD_MS - 1, ["a"]],
    ["at the bound: grey again", run(ok("a"), down(0, "a")), STREAM_HOLD_MS, []],
    ["still down keeps its first time", run(ok("a"), down(0, "a"), down(50_000, "a")), STREAM_HOLD_MS, []],
    ["up then down again restarts the clock", run(ok("a"), down(0, "a"), down(50_000), down(55_000, "a")), STREAM_HOLD_MS, ["a"]],
    ["stream up", run(ok("a"), down(0, "a"), down(1_000)), 2_000, []],
  ])("%s", (_label, s, now, held) => {
    expect([...heldAccounts(s, now)]).toEqual(held);
  });

  it("the hold spans the whole follow-up schedule", () => {
    expect(STREAM_HOLD_MS).toBe(180_000);
  });

  it("same result twice keeps the state object", () => {
    const s = run(ok("a"), down(0, "a"));
    expect(holdReducer(s, ok("a"))).toBe(s);
    expect(holdReducer(s, down(9, "a"))).toBe(s);
  });

  it.each<[string, HoldState, number | null]>([
    ["nothing held", run(down(0, "a")), null],
    ["earliest held end", run(ok("a", "b"), down(0, "a"), down(5_000, "a", "b")), STREAM_HOLD_MS],
  ])("holdExpiry: %s", (_label, s, at) => {
    expect(holdExpiry(s, 6_000)).toBe(at);
  });
});

describe("inboxReads", () => {
  const page = { scope: "t", cell: "s02", offset: 0 };
  const asking: CellsState = { scope: "t", cells: { s02: { 0: {
    offset: 0, accounts: ["a", "b"], asking: ["a", "b"], outcome: "none", late: false, recovering: false, failed: [], misses: {},
  } } } };
  it.each<[string, Action, HoldAction | null]>([
    ["answered: failed and retryable are not ok", { ...page, type: "answered", asked: ["a", "b", "c"], failed: ["b"], retryable: ["c"] },
      { type: "read", ok: ["a"], failed: ["b"] }],
    ["cell failed: every asked Creator failed", { ...page, type: "failed" }, { type: "read", ok: [], failed: ["a", "b"] }],
    ["cell timed out", { ...page, type: "timedOut" }, { type: "read", ok: [], failed: ["a", "b"] }],
    ["late is no result", { ...page, type: "late" }, null],
  ])("%s", (_label, a, want) => {
    expect(inboxReads(a.type === "answered" ? INITIAL_CELLS : asking, a)).toEqual(want);
  });
});
