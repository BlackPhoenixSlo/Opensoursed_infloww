import { describe, expect, it } from "vitest";

import { perfMeta } from "./perfKinds";
import { perfLog, perfSnapshot } from "./perfLog";
import {
  CHAT_OPEN_KEY, chatOpenOf, chatOpenState, creatorCached, HOVER_TTL_MS, creatorOutcome, type CreatorView, type InboxCreator, inboxLoadStep,
  type InboxLoad, MODEL_SWITCH_KEY, modelSwitchState, nextCheckpointIn, spansInit, spansReduce, type SpanAction, type SpanRow,
  type SpansState, threadCached, type ThreadState, type ThreadView, WAIT_KINDS, waitCauses, type WarmTrigger,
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
  ({ type: "start", key: CHAT_OPEN_KEY, kind: "chat.open", view, opId, accountId, fg, at: fg });
const settle = (opId: string, fg: number, empty = false): SpanAction =>
  ({ type: "end", key: CHAT_OPEN_KEY, opId, fg, empty });
const visible = (ids: string[], fg: number, owner = "f1"): SpanAction =>
  ({ type: "visible", owner, ids, opIds: ids.map((id) => `g-${id}-${fg}`), fg });
const brief = (r: SpanRow) => [r.opId, r.phase, r.meta];
const COLD = { warm: "miss", warmedBy: "none" } as const;
const warm = (view: string, trigger: WarmTrigger, accountId = "a1", at = 0): SpanAction =>
  ({ type: "warm", view, trigger, opId: `w-${trigger}`, accountId, at });
const hot = (view: string, opId: string, fg: number, accountId = "a1"): SpanAction =>
  ({ type: "start", key: CHAT_OPEN_KEY, kind: "chat.open", view, opId, accountId, fg, cached: true, at: fg });
const sw = (accountId: string, opId: string, fg: number): SpanAction =>
  ({ type: "start", key: MODEL_SWITCH_KEY, kind: "model.switch", view: accountId, opId, accountId, fg });
const swEnd = (opId: string, fg: number): SpanAction => ({ type: "end", key: MODEL_SWITCH_KEY, opId, fg });
const loading = (ids: string[], fg: number, causes: Record<string, "deadline" | "answer_failed"> = {}): SpanAction =>
  ({ type: "visible", kind: "wait.inbox.loading", owner: "f1", ids, causes, opIds: ids.map((id) => `l-${id}-${fg}`), fg });
const empty = (shown: boolean, fg: number, owner = "f1", unanswered?: boolean): SpanAction =>
  ({ type: "empty", owner, shown, opId: `e-${fg}`, fg, unanswered });

describe("spansReduce", () => {
  it.each<[string, SpanAction[], unknown[]]>([
    ["chat.open start then painted", [open("a1:1", "o1", 100), settle("o1", 900)], [
      ["o1", "start", { accountId: "a1", ...COLD }],
      ["o1", "done", { accountId: "a1", ...COLD, fgMs: 800, empty: false }],
    ]],
    ["empty thread settles", [open("a1:1", "o1", 0), settle("o1", 300, true)], [
      ["o1", "start", { accountId: "a1", ...COLD }],
      ["o1", "done", { accountId: "a1", ...COLD, fgMs: 300, empty: true }],
    ]],
    ["new generation cancels the first, late settle of the first ignored", [
      open("a1:1", "o1", 0), open("a2:2", "o2", 50, "a2"), settle("o1", 60), settle("o2", 400),
    ], [
      ["o1", "start", { accountId: "a1", ...COLD }],
      ["o1", "error", { accountId: "a1", ...COLD, fgMs: 50, errName: "aborted" }],
      ["o2", "start", { accountId: "a2", ...COLD }],
      ["o2", "done", { accountId: "a2", ...COLD, fgMs: 350, empty: false }],
    ]],
    ["same view clicked twice keeps one span", [open("a1:1", "o1", 0), open("a1:1", "o2", 10), settle("o1", 200)], [
      ["o1", "start", { accountId: "a1", ...COLD }],
      ["o1", "done", { accountId: "a1", ...COLD, fgMs: 200, empty: false }],
    ]],
    ["settle with no open span emits nothing", [settle("o1", 10)], []],
    ["thread error ends the span", [open("a1:1", "o1", 0), { type: "end", key: CHAT_OPEN_KEY, opId: "o1", fg: 70, errName: "timeout" }], [
      ["o1", "start", { accountId: "a1", ...COLD }],
      ["o1", "error", { accountId: "a1", ...COLD, fgMs: 70, errName: "timeout" }],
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
      ["o1", "start", { accountId: "a1", ...COLD }],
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
      ["o1", "start", { accountId: "a1", ...COLD }],
    ]],
    ["abandon cancels open grey spans only", [visible(["c1"], 0), open("a1:1", "o1", 0), { type: "abandon", kind: "wait.inbox.grey", fg: 20 }], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["o1", "start", { accountId: "a1", ...COLD }],
      ["g-c1-0", "error", { accountId: "c1", fgMs: 20, errName: "aborted" }],
    ]],
    ["A → B → A: the first A's late settle leaves the third span open", [
      open("a1:1", "o1", 0), open("a2:2", "o2", 10), open("a1:1", "o3", 20), settle("o1", 30), settle("o3", 90),
    ], [
      ["o1", "start", { accountId: "a1", ...COLD }],
      ["o1", "error", { accountId: "a1", ...COLD, fgMs: 10, errName: "aborted" }],
      ["o2", "start", { accountId: "a1", ...COLD }],
      ["o2", "error", { accountId: "a1", ...COLD, fgMs: 10, errName: "aborted" }],
      ["o3", "start", { accountId: "a1", ...COLD }],
      ["o3", "done", { accountId: "a1", ...COLD, fgMs: 70, empty: false }],
    ]],
    ["Back abandons the open, reopening the same thread starts a new span", [
      open("a1:1", "o1", 0), { type: "abandon", kind: "chat.open", fg: 40 }, open("a1:1", "o2", 50), settle("o2", 80),
    ], [
      ["o1", "start", { accountId: "a1", ...COLD }],
      ["o1", "error", { accountId: "a1", ...COLD, fgMs: 40, errName: "aborted" }],
      ["o2", "start", { accountId: "a1", ...COLD }],
      ["o2", "done", { accountId: "a1", ...COLD, fgMs: 30, empty: false }],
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
    ["a loading wait carries its cause on enter and leave", [loading(["c1"], 0, { c1: "deadline" }), loading([], 700)], [
      ["l-c1-0", "start", { accountId: "c1", cause: "deadline" }],
      ["l-c1-0", "done", { accountId: "c1", cause: "deadline", fgMs: 700 }],
    ]],
    ["wait kinds are separate: grey clearing leaves the loading span open", [
      visible(["c1"], 0), loading(["c1"], 0, { c1: "answer_failed" }), visible([], 50),
    ], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["l-c1-0", "start", { accountId: "c1", cause: "answer_failed" }],
      ["g-c1-0", "done", { accountId: "c1", fgMs: 50 }],
    ]],
    ["empty shown with no grey Creator: falseEmpty false on enter and leave", [empty(true, 0), empty(false, 400)], [
      ["e-0", "start", { accountId: null, falseEmpty: false }],
      ["e-0", "done", { accountId: null, falseEmpty: false, fgMs: 400 }],
    ]],
    ["empty shown over the inbox's own grey Creator: falseEmpty true", [visible(["c1"], 0), empty(true, 10)], [
      ["g-c1-0", "start", { accountId: "c1" }],
      ["e-10", "start", { accountId: null, falseEmpty: true }],
    ]],
    ["empty shown twice keeps one span; leave with none open emits nothing", [empty(false, 0), empty(true, 5), empty(true, 9)], [
      ["e-5", "start", { accountId: null, falseEmpty: false }],
    ]],
    ["a loading wait past 60 s checkpoints once", [loading(["c1"], 0), { type: "tick", fg: 60_000 }, { type: "tick", fg: 61_000 }], [
      ["l-c1-0", "start", { accountId: "c1" }],
      ["l-c1-0", "waiting", { accountId: "c1", fgMs: 60_000 }],
    ]],
    ["a grey Creator appearing under an open empty text latches falseEmpty onto its leave", [
      empty(true, 0), visible(["c1"], 10), empty(false, 20),
    ], [
      ["e-0", "start", { accountId: null, falseEmpty: false }],
      ["g-c1-10", "start", { accountId: "c1" }],
      ["e-0", "done", { accountId: null, falseEmpty: true, fgMs: 20 }],
    ]],
    ["empty shown while a Creator's read failed: falseEmpty true", [empty(true, 0, "f1", true), empty(false, 5)], [
      ["e-0", "start", { accountId: null, falseEmpty: true }],
      ["e-0", "done", { accountId: null, falseEmpty: true, fgMs: 5 }],
    ]],
    ["a read failing after the empty text opened latches falseEmpty", [
      empty(true, 0), { type: "falseEmpty", owner: "f1", fg: 3, unanswered: true }, empty(false, 5),
    ], [
      ["e-0", "start", { accountId: null, falseEmpty: false }],
      ["e-0", "done", { accountId: null, falseEmpty: true, fgMs: 5 }],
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

describe("chat.warm and chat.open warm", () => {
  const hover = { warm: "hit", warmedBy: "hover" } as const;
  it.each<[string, SpanAction[], unknown[]]>([
    ["hover warm then click on the filled thread: chat.warm trigger=hover, chat.open warm=hit warmedBy=hover", [
      warm("a1:1", "hover"), hot("a1:1", "o1", 0), settle("o1", 90),
    ], [
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["o1", "start", { accountId: "a1", ...hover }],
      ["o1", "done", { accountId: "a1", ...hover, fgMs: 90, empty: false }],
    ]],
    ["hovered but nothing cached at click: partial", [warm("a1:1", "hover"), open("a1:1", "o1", 0)], [
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["o1", "start", { accountId: "a1", warm: "partial", warmedBy: "hover" }],
    ]],
    ["focus warm counts as a dwell warm", [warm("a1:1", "focus"), hot("a1:1", "o1", 0)], [
      ["w-focus", "start", { accountId: "a1", trigger: "focus" }],
      ["o1", "start", { accountId: "a1", ...hover }],
    ]],
    ["press on a cold thread: miss, none", [warm("a1:1", "press"), open("a1:1", "o1", 0)], [
      ["w-press", "start", { accountId: "a1", trigger: "press" }],
      ["o1", "start", { accountId: "a1", ...COLD }],
    ]],
    ["cached with no hover (press or Enter): hit, prefetch", [warm("a1:1", "press"), hot("a1:1", "o1", 0), hot("a1:2", "o2", 5)], [
      ["w-press", "start", { accountId: "a1", trigger: "press" }],
      ["o1", "start", { accountId: "a1", warm: "hit", warmedBy: "prefetch" }],
      ["o1", "error", { accountId: "a1", warm: "hit", warmedBy: "prefetch", fgMs: 5, errName: "aborted" }],
      ["o2", "start", { accountId: "a1", warm: "hit", warmedBy: "prefetch" }],
    ]],
    ["press after a hover keeps the hover credit", [warm("a1:1", "hover"), warm("a1:1", "press"), hot("a1:1", "o1", 0)], [
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["w-press", "start", { accountId: "a1", trigger: "press" }],
      ["o1", "start", { accountId: "a1", ...hover }],
    ]],
    ["another thread's warm credits nothing", [warm("a1:2", "hover"), open("a1:1", "o1", 0)], [
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["o1", "start", { accountId: "a1", ...COLD }],
    ]],
    ["an open uses up its hover: the reopen after Back is credited to the cache", [
      warm("a1:1", "hover"), hot("a1:1", "o1", 0), { type: "abandon", kind: "chat.open", fg: 5 }, hot("a1:1", "o2", 9),
    ], [
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["o1", "start", { accountId: "a1", ...hover }],
      ["o1", "error", { accountId: "a1", ...hover, fgMs: 5, errName: "aborted" }],
      ["o2", "start", { accountId: "a1", warm: "hit", warmedBy: "prefetch" }],
    ]],
    ["a hover still counts at its expiry bound", [warm("a1:1", "hover"), open("a1:1", "o1", HOVER_TTL_MS)], [
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["o1", "start", { accountId: "a1", warm: "partial", warmedBy: "hover" }],
    ]],
    ["an old hover with nothing cached: miss, none", [warm("a1:1", "hover"), open("a1:1", "o1", HOVER_TTL_MS + 1)], [
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["o1", "start", { accountId: "a1", ...COLD }],
    ]],
    ["an old hover with a cache: credited to the prefetch", [warm("a1:1", "hover"), hot("a1:1", "o1", 3_600_000)], [
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["o1", "start", { accountId: "a1", warm: "hit", warmedBy: "prefetch" }],
    ]],
    ["a fresh re-hover renews an old one", [warm("a1:1", "hover"), warm("a1:1", "hover", "a1", 3_600_000), open("a1:1", "o1", 3_600_100)], [
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["w-hover", "start", { accountId: "a1", trigger: "hover" }],
      ["o1", "start", { accountId: "a1", warm: "partial", warmedBy: "hover" }],
    ]],
  ])("%s", (_n, actions, want) => {
    expect(run(actions).rows.map(brief)).toEqual(want);
  });

  it("hover entries stay bounded, newest kept", () => {
    const { state } = run(Array.from({ length: 200 }, (_, i) => warm(`a1:${i}`, "hover")));
    expect(state.warm.length).toBe(50);
    expect(state.warm.at(-1)?.view).toBe("a1:199");
  });
});

describe("model.switch", () => {
  it.each<[string, SpanAction[], unknown[]]>([
    ["tab click ends when that Creator's list paints", [sw("b", "s1", 0), swEnd("s1", 300)], [
      ["s1", "start", { accountId: "b" }],
      ["s1", "done", { accountId: "b", fgMs: 300 }],
    ]],
    ["switch A→B then A→C before paint: B cancelled, C usable, B's late paint ignored", [
      sw("b", "s1", 0), sw("c", "s2", 40), swEnd("s1", 60), swEnd("s2", 500),
    ], [
      ["s1", "start", { accountId: "b" }],
      ["s1", "error", { accountId: "b", fgMs: 40, errName: "aborted" }],
      ["s2", "start", { accountId: "c" }],
      ["s2", "done", { accountId: "c", fgMs: 460 }],
    ]],
    ["a failed list ends it in error with a bounded code", [sw("b", "s1", 0), { type: "end", key: MODEL_SWITCH_KEY, opId: "s1", fg: 70, errName: "network" }], [
      ["s1", "start", { accountId: "b" }],
      ["s1", "error", { accountId: "b", fgMs: 70, errName: "network" }],
    ]],
    ["leaving the Creator aborts it; re-entry starts a new generation", [
      sw("b", "s1", 0), { type: "abandon", kind: "model.switch", fg: 30 }, sw("b", "s2", 50), swEnd("s1", 60), swEnd("s2", 90),
    ], [
      ["s1", "start", { accountId: "b" }],
      ["s1", "error", { accountId: "b", fgMs: 30, errName: "aborted" }],
      ["s2", "start", { accountId: "b" }],
      ["s2", "done", { accountId: "b", fgMs: 40 }],
    ]],
    ["a model.switch and a chat.open run side by side", [sw("b", "s1", 0), open("a1:1", "o1", 10), swEnd("s1", 50)], [
      ["s1", "start", { accountId: "b" }],
      ["o1", "start", { accountId: "a1", ...COLD }],
      ["s1", "done", { accountId: "b", fgMs: 50 }],
    ]],
  ])("%s", (_n, actions, want) => {
    expect(run(actions).rows.map(brief)).toEqual(want);
  });
});

describe("modelSwitchState", () => {
  it.each<[string, string, readonly (string | undefined)[], string, boolean, string]>([
    ["the new Creator's rows on screen", "b", ["b", "b"], "rows", false, "painted"],
    ["the new Creator's rows beat a failed refetch", "b", ["b"], "rows", true, "painted"],
    ["old Creator's rows still on screen", "b", ["a", "a"], "rows", false, "loading"],
    ["mixed rows during the swap", "b", ["b", "a"], "rows", false, "loading"],
    ["unstamped rows prove nothing", "b", [undefined], "rows", false, "loading"],
    ["skeleton", "b", [], "skeleton", false, "loading"],
    ["settled empty list", "b", [], "empty", false, "painted"],
    ["waiting on a grey Creator", "b", [], "wait", false, "loading"],
    ["failed list with no rows", "b", [], "wait", true, "error"],
    ["failed list with only the old Creator's rows", "b", ["a"], "rows", true, "error"],
  ])("%s", (_n, target, ids, state, isError, want) => {
    expect(modelSwitchState(target, ids, state, isError)).toBe(want);
  });
});

describe("threadCached", () => {
  it.each<[string, unknown, boolean]>([
    ["nothing cached", undefined, false],
    ["stale empty cache cannot paint the thread", [], false],
    ["cached message rows", [{ id: 1 }], true],
    ["non-array junk", {}, false],
  ])("%s", (_n, data, want) => {
    expect(threadCached(data)).toBe(want);
  });
});

describe("ticket 17 kinds through the real perfLog", () => {
  it("every key chat.warm, chat.open and model.switch send survives", () => {
    const rows = [
      ...run([
        warm("100000001:1", "hover", "100000001"), hot("100000001:1", "o1", 0, "100000001"), settle("o1", 80),
      ]).rows,
      ...run([sw("100000002", "s1", 0), sw("100000003", "s2", 10), swEnd("s2", 90)]).rows,
    ];
    expect(new Set(rows.map((r) => r.kind))).toEqual(new Set(["chat.warm", "chat.open", "model.switch"]));
    const dropped = rows.flatMap((r) => {
      perfLog(`op:${r.opId}`, r.kind, r.phase, r.meta);
      const evt = perfSnapshot().at(-1)!;
      return Object.entries(r.meta).filter(([, v]) => v != null).flatMap(([k, v]) =>
        evt.meta?.[k] === v ? [] : [`${r.kind}/${r.phase}/${k}`]);
    });
    expect(dropped).toEqual([]);
  });
});

describe("nextCheckpointIn", () => {
  it.each<[string, SpanAction[], number, number | null]>([
    ["nothing open", [], 0, null],
    ["chat.open never checkpoints", [open("a1:1", "o1", 0)], 0, null],
    ["earliest grey deadline wins", [visible(["c1"], 0), visible(["c1", "c2"], 30_000)], 40_000, 20_000],
    ["overdue is 0", [visible(["c1"], 0)], 75_000, 0],
    ["checkpointed spans drop out", [visible(["c1"], 0), { type: "tick", fg: 60_000 }], 60_000, null],
    ["checkpointed loading spans drop out", [loading(["c1"], 0), { type: "tick", fg: 60_000 }], 60_000, null],
  ])("%s", (_n, actions, fg, want) => {
    expect(nextCheckpointIn(run(actions).state, fg)).toBe(want);
  });
});

describe("creatorOutcome", () => {
  const v = (over: Partial<CreatorView>): CreatorView =>
    ({ down: false, grey: false, loading: false, settling: false, hasRows: false, live: true, ...over });
  it.each<[string, CreatorView, ReturnType<typeof creatorOutcome>]>([
    ["answered with rows", v({ hasRows: true }), "rows"],
    ["answered with none", v({}), "empty"],
    ["still loading", v({ loading: true, hasRows: true }), null],
    ["first fetch in flight", v({ settling: true }), null],
    ["grey, nothing shown", v({ grey: true }), "grey"],
    ["grey, cached rows shown", v({ grey: true, hasRows: true }), "cached"],
    ["not live, cached rows shown", v({ live: false, hasRows: true }), "cached"],
    ["Cell down beats loading", v({ down: true, loading: true }), "down"],
  ])("%s", (_n, view, want) => {
    expect(creatorOutcome(view)).toBe(want);
  });
});

describe("creatorCached", () => {
  const v = (over: Partial<CreatorView>): CreatorView =>
    ({ down: false, grey: false, loading: false, settling: false, hasRows: true, live: true, ...over });
  it.each<[string, CreatorView, boolean]>([
    ["live rows", v({}), false],
    ["seed rows on screen before the live answer", v({ live: false, settling: true }), true],
    ["loading Creator with rows on screen", v({ loading: true }), true],
    ["grey Creator whose rows the group filter hides", v({ grey: true, hasRows: false }), false],
    ["down Creator", v({ down: true, grey: true }), false],
  ])("%s", (_n, view, want) => {
    expect(creatorCached(view)).toBe(want);
    if (!view.loading && !view.settling) expect(creatorOutcome(view) === "cached").toBe(want);
  });
});

describe("waitCauses", () => {
  it("keeps only causes actually found", () => {
    expect(waitCauses(["a", "b", "c"], new Map([["a", "roster"], ["c", "stream_down"], ["z", "map_failed"]]))).toEqual({
      a: "roster", c: "stream_down",
    });
  });
});

describe("stored wait rows", () => {
  it.each(WAIT_KINDS)("%s keeps cause through the registry sanitizer", (kind) => {
    const { rows } = run([
      { type: "visible", kind, owner: "f1", ids: ["100000001"], causes: { 100000001: "deadline" }, opIds: ["w1"], fg: 0 },
      { type: "visible", kind, owner: "f1", ids: [], opIds: [], fg: 40 },
    ]);
    expect(rows.map((r) => [r.phase, perfMeta(r.kind, r.meta)])).toEqual([
      ["start", { accountId: "100000001", cause: "deadline" }],
      ["done", { accountId: "100000001", cause: "deadline", fgMs: 40 }],
    ]);
  });
});

describe("ticket kinds through the real perfLog", () => {
  const sentRows = (): [string, string, Record<string, unknown>][] => {
    const waits = WAIT_KINDS.flatMap((kind) => run([
      { type: "visible", kind, owner: "f1", ids: ["100000001", "100000002"], causes: { 100000001: "roster", 100000002: "deadline" }, opIds: ["w1", "w2"], fg: 0 },
      { type: "tick", fg: 61_000 },
      { type: "visible", kind, owner: "f1", ids: [], lost: ["100000002"], opIds: [], fg: 62_000 },
    ]).rows);
    const empty = run([
      { type: "visible", owner: "f1", ids: ["100000003"], opIds: ["g1"], fg: 0 },
      { type: "empty", owner: "f1", shown: true, opId: "e1", fg: 10 },
      { type: "falseEmpty", owner: "f1", fg: 20 },
      { type: "empty", owner: "f1", shown: false, opId: "e1", fg: 30 },
    ]).rows;
    const creators = inboxLoadStep(null, "k", [{ accountId: "100000004", outcome: "grey", cell: "s02" }], false, 5).out;
    return [
      ...[...waits, ...empty].map((r): [string, string, Record<string, unknown>] => [r.kind, r.phase, r.meta]),
      ...creators.map((r): [string, string, Record<string, unknown>] => ["inbox.creator", "done", { ...r }]),
    ];
  };
  it("every key the ticket sends survives, in meta or the envelope", () => {
    const rows = sentRows();
    expect(new Set(rows.map(([k]) => k))).toEqual(new Set([...WAIT_KINDS, "wait.inbox.empty", "inbox.creator"]));
    const dropped = rows.flatMap(([kind, phase, meta]) => {
      perfLog(`op:${kind}`, kind, phase as "done", meta);
      const evt = perfSnapshot().at(-1)!;
      return Object.entries(meta).filter(([, v]) => v != null).flatMap(([k, v]) => {
        const got = k === "cell" ? evt.cell : evt.meta?.[k];
        return got === v ? [] : [`${kind}/${phase}/${k}`];
      });
    });
    expect(dropped).toEqual([]);
  });
  it("inbox.creator's cell lands in the envelope, not meta", () => {
    perfLog("op:ic", "inbox.creator", "done", { accountId: "100000004", outcome: "rows", fgMs: 9, cell: "s02" });
    const evt = perfSnapshot().at(-1)!;
    expect([evt.cell, evt.accountId, evt.meta]).toEqual(["s02", "100000004", expect.not.objectContaining({ cell: expect.anything() })]);
    expect(evt.meta).toMatchObject({ accountId: "100000004", outcome: "rows", fgMs: 9 });
  });
});

describe("inboxLoadStep", () => {
  const c = (accountId: string, outcome: InboxCreator["outcome"], cell?: string): InboxCreator => ({ accountId, outcome, cell });
  const steps = (list: [string, InboxCreator[] | null, boolean, number][]) => {
    let load: InboxLoad | null = null;
    return list.flatMap(([key, creators, fetching, fg]) => {
      const next = inboxLoadStep(load, key, creators, fetching, fg);
      load = next.load;
      return next.out;
    });
  };
  it("one row per Creator per load, fgMs from the load's start, Cell kept", () => {
    expect(steps([
      ["k", [c("a", null, "s02"), c("b", null, "s03")], true, 100],
      ["k", [c("a", "rows", "s02"), c("b", null, "s03")], false, 900],
      ["k", [c("a", "rows", "s02"), c("b", "grey", "s03")], false, 1_400],
      ["k", [c("a", "rows", "s02"), c("b", "grey", "s03")], false, 2_000],
    ])).toEqual([
      { accountId: "a", outcome: "rows", fgMs: 800, cell: "s02" },
      { accountId: "b", outcome: "grey", fgMs: 1_300, cell: "s03" },
    ]);
  });
  it("a new fetch starts a new load; a new query key with the same Creators too", () => {
    expect(steps([
      ["k", [c("a", "empty")], false, 0],
      ["k", [c("a", null)], true, 50],
      ["k", [c("a", "rows")], false, 80],
      ["k2", [c("a", "rows")], false, 90],
    ])).toEqual([
      { accountId: "a", outcome: "empty", fgMs: 0 },
      { accountId: "a", outcome: "rows", fgMs: 30 },
      { accountId: "a", outcome: "rows", fgMs: 0 },
    ]);
  });
  it("a hidden pane emits nothing and keeps the load: reopening repeats no row", () => {
    expect(steps([
      ["k", [c("a", "rows")], false, 0],
      ["k", null, false, 10],
      ["k", [c("a", "rows")], false, 20],
    ])).toEqual([{ accountId: "a", outcome: "rows", fgMs: 0 }]);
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
