import { describe, expect, it } from "vitest";

import {
  CHAT_OPEN_KEY, chatOpenOf, chatOpenState, nextCheckpointIn, spansInit, spansReduce, type SpanAction, type SpanRow,
  type SpansState, type ThreadState, type ThreadView,
} from "./perfSpans";

const run = (actions: SpanAction[], from: SpansState = spansInit()) => {
  const rows: SpanRow[] = [];
  const state = actions.reduce((s, a) => {
    const next = spansReduce(s, a);
    rows.push(...next.out);
    return next;
  }, from);
  return { state, rows };
};
const open = (view: string, opId: string, fg: number, accountId = "a1"): SpanAction =>
  ({ type: "start", key: CHAT_OPEN_KEY, kind: "chat.open", view, opId, accountId, fg });
const settle = (opId: string, fg: number, empty = false): SpanAction =>
  ({ type: "end", key: CHAT_OPEN_KEY, opId, fg, empty });
const visible = (ids: string[], fg: number, owner = "f1"): SpanAction =>
  ({ type: "visible", owner, ids, opIds: ids.map((id) => `g-${id}-${fg}`), fg });
const brief = (r: SpanRow) => [r.opId, r.phase, r.meta];

describe("spansReduce", () => {
  it.each<[string, SpanAction[], unknown[]]>([
    ["chat.open start then painted", [open("a1:1", "o1", 100), settle("o1", 900)], [
      ["o1", "start", { accountId: "a1" }],
      ["o1", "done", { accountId: "a1", fgMs: 800, empty: false }],
    ]],
    ["empty thread settles", [open("a1:1", "o1", 0), settle("o1", 300, true)], [
      ["o1", "start", { accountId: "a1" }],
      ["o1", "done", { accountId: "a1", fgMs: 300, empty: true }],
    ]],
    ["new generation cancels the first, late settle of the first ignored", [
      open("a1:1", "o1", 0), open("a2:2", "o2", 50, "a2"), settle("o1", 60), settle("o2", 400),
    ], [
      ["o1", "start", { accountId: "a1" }],
      ["o1", "error", { accountId: "a1", fgMs: 50, errName: "aborted" }],
      ["o2", "start", { accountId: "a2" }],
      ["o2", "done", { accountId: "a2", fgMs: 350, empty: false }],
    ]],
    ["same view clicked twice keeps one span", [open("a1:1", "o1", 0), open("a1:1", "o2", 10), settle("o1", 200)], [
      ["o1", "start", { accountId: "a1" }],
      ["o1", "done", { accountId: "a1", fgMs: 200, empty: false }],
    ]],
    ["settle with no open span emits nothing", [settle("o1", 10)], []],
    ["thread error ends the span", [open("a1:1", "o1", 0), { type: "end", key: CHAT_OPEN_KEY, opId: "o1", fg: 70, errName: "timeout" }], [
      ["o1", "start", { accountId: "a1" }],
      ["o1", "error", { accountId: "a1", fgMs: 70, errName: "timeout" }],
    ]],
    ["grey per Creator starts and ends when it clears", [visible(["c1", "c2"], 0), visible(["c2"], 400), visible([], 900)], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c2-0", "start", { accountId: "c2" }],
      ["g-c1-0", "done", { accountId: "c1", fgMs: 400 }],
      ["g-c2-0", "done", { accountId: "c2", fgMs: 900 }],
    ]],
    ["a Creator that leaves grey because its Cell went down ends in error, never done", [
      visible(["c1", "c2"], 0), { type: "visible", owner: "f1", ids: ["c2"], lost: ["c1"], opIds: ["x"], fg: 400 },
    ], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c2-0", "start", { accountId: "c2" }],
      ["g-c1-0", "error", { accountId: "c1", fgMs: 400, errName: "timeout" }],
    ]],
    ["grey still open keeps its span across updates", [visible(["c1"], 0), visible(["c1", "c2"], 100)], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c2-100", "start", { accountId: "c2" }],
    ]],
    ["60 s checkpoint once, lower bound", [visible(["c1"], 0), { type: "tick", fg: 59_999 }, { type: "tick", fg: 60_000 }, { type: "tick", fg: 90_000 }], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c1-0", "waiting", { accountId: "c1", fgMs: 60_000 }],
    ]],
    ["no checkpoint for chat.open", [open("a1:1", "o1", 0), { type: "tick", fg: 120_000 }], [
      ["o1", "start", { accountId: "a1" }],
    ]],
    ["falseEmpty once per open grey span", [visible(["c1", "c2"], 0), { type: "falseEmpty", owner: "f1", fg: 30 }, { type: "falseEmpty", owner: "f1", fg: 40 }], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c2-0", "start", { accountId: "c2" }],
      ["g-c1-0", "waiting", { accountId: "c1", fgMs: 30, falseEmpty: true }],
      ["g-c2-0", "waiting", { accountId: "c2", fgMs: 30, falseEmpty: true }],
    ]],
    ["falseEmpty flags only the empty inbox's own grey spans", [
      visible(["c1"], 0, "a"), visible(["c2"], 0, "b"), { type: "falseEmpty", owner: "b", fg: 5 },
    ], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c2-0", "start", { accountId: "c2" }],
      ["g-c2-0", "waiting", { accountId: "c2", fgMs: 5, falseEmpty: true }],
    ]],
    ["falseEmpty with no grey span emits nothing", [open("a1:1", "o1", 0), { type: "falseEmpty", owner: "f1", fg: 5 }], [
      ["o1", "start", { accountId: "a1" }],
    ]],
    ["abandon cancels open grey spans only", [visible(["c1"], 0), open("a1:1", "o1", 0), { type: "abandon", kind: "wait.inbox.grey", fg: 20 }], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["o1", "start", { accountId: "a1" }],
      ["g-c1-0", "error", { accountId: "c1", fgMs: 20, errName: "aborted" }],
    ]],
    ["A → B → A: the first A's late settle leaves the third span open", [
      open("a1:1", "o1", 0), open("a2:2", "o2", 10), open("a1:1", "o3", 20), settle("o1", 30), settle("o3", 90),
    ], [
      ["o1", "start", { accountId: "a1" }],
      ["o1", "error", { accountId: "a1", fgMs: 10, errName: "aborted" }],
      ["o2", "start", { accountId: "a1" }],
      ["o2", "error", { accountId: "a1", fgMs: 10, errName: "aborted" }],
      ["o3", "start", { accountId: "a1" }],
      ["o3", "done", { accountId: "a1", fgMs: 70, empty: false }],
    ]],
    ["Back abandons the open, reopening the same thread starts a new span", [
      open("a1:1", "o1", 0), { type: "abandon", kind: "chat.open", fg: 40 }, open("a1:1", "o2", 50), settle("o2", 80),
    ], [
      ["o1", "start", { accountId: "a1" }],
      ["o1", "error", { accountId: "a1", fgMs: 40, errName: "aborted" }],
      ["o2", "start", { accountId: "a1" }],
      ["o2", "done", { accountId: "a1", fgMs: 30, empty: false }],
    ]],
    ["grey clearing past 60 s before a tick still stores its checkpoint", [visible(["c1"], 0), visible([], 60_001)], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c1-0", "waiting", { accountId: "c1", fgMs: 60_001 }],
      ["g-c1-0", "done", { accountId: "c1", fgMs: 60_001 }],
    ]],
    ["grey abandoned past 60 s stores its checkpoint before the abort", [
      visible(["c1"], 0), { type: "abandon", kind: "wait.inbox.grey", owner: "f1", fg: 61_000 },
    ], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c1-0", "waiting", { accountId: "c1", fgMs: 61_000 }],
      ["g-c1-0", "error", { accountId: "c1", fgMs: 61_000, errName: "aborted" }],
    ]],
    ["checkpointed grey clears with no second waiting", [visible(["c1"], 0), { type: "tick", fg: 60_000 }, visible([], 70_000)], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c1-0", "waiting", { accountId: "c1", fgMs: 60_000 }],
      ["g-c1-0", "done", { accountId: "c1", fgMs: 70_000 }],
    ]],
    ["a replacing inbox adopts the grey span; the old one's abandon leaves it open", [
      visible(["c1"], 0, "old"), visible(["c1"], 10, "new"),
      { type: "abandon", kind: "wait.inbox.grey", owner: "old", fg: 20 }, visible([], 500, "new"),
    ], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["g-c1-0", "done", { accountId: "c1", fgMs: 500 }],
    ]],
    ["another inbox's set change leaves spans it does not own", [visible(["c1"], 0, "a"), visible([], 10, "b")], [
      ["g-c1-0", "start", { accountId: "c1" }],
    ]],
  ])("%s", (_n, actions, want) => {
    expect(run(actions).rows.map(brief)).toEqual(want);
  });

  it("one terminal row per span", () => {
    const { rows, state } = run([open("a:1", "o1", 0), open("a:2", "o2", 1), open("a:3", "o3", 2), settle("o3", 9)]);
    const terminal = rows.filter((r) => r.phase === "done" || r.phase === "error").map((r) => r.opId);
    expect(terminal).toEqual(["o1", "o2", "o3"]);
    expect(state.open).toEqual({});
  });

  it("an action that changes nothing emits nothing", () => {
    const { state } = run([visible(["c1"], 0)]);
    const next = spansReduce(state, visible(["c1"], 5));
    expect(next.out).toEqual([]);
    expect(next.open).toBe(state.open);
  });

  it("chatOpenOf gives the open span's generation for its thread only", () => {
    const { state } = run([open("a1:1", "o1", 0)]);
    expect(chatOpenOf(state, "a1:1")).toBe("o1");
    expect(chatOpenOf(state, "a1:2")).toBeNull();
  });
});

describe("nextCheckpointIn", () => {
  it.each<[string, SpanAction[], number, number | null]>([
    ["nothing open", [], 0, null],
    ["chat.open never checkpoints", [open("a1:1", "o1", 0)], 0, null],
    ["earliest grey deadline wins", [visible(["c1"], 0), visible(["c1", "c2"], 30_000)], 40_000, 20_000],
    ["overdue is 0", [visible(["c1"], 0)], 75_000, 0],
    ["checkpointed spans drop out", [visible(["c1"], 0), { type: "tick", fg: 60_000 }], 60_000, null],
  ])("%s", (_n, actions, fg, want) => {
    expect(nextCheckpointIn(run(actions).state, fg)).toBe(want);
  });
});

describe("chatOpenState", () => {
  const t = (over: Partial<ThreadView>): ThreadView =>
    ({ hasRealHistory: false, count: 0, isLoading: false, isError: false, fetchSettled: false, ...over });
  it.each<[string, ThreadView, ThreadState]>([
    ["cold, nothing yet", t({ isLoading: true }), "loading"],
    ["preview/synthetic only, OF held", t({ count: 2 }), "loading"],
    ["preview/synthetic only, OF page settled", t({ count: 1, fetchSettled: true }), "painted"],
    ["preview/synthetic only, OF failed", t({ count: 1, isError: true }), "error"],
    ["real history paints at once, even one message", t({ hasRealHistory: true, count: 1 }), "painted"],
    ["real history beats a failed refetch", t({ hasRealHistory: true, count: 1, isError: true }), "painted"],
    ["settled and really empty", t({ fetchSettled: true }), "empty"],
    ["no rows, fetch still running", t({}), "loading"],
    ["no rows, OF failed", t({ isError: true }), "error"],
  ])("%s", (_n, view, want) => {
    expect(chatOpenState(view)).toBe(want);
  });
});
