import { describe, expect, it } from "vitest";

import type { MassQueueSending } from "@/hooks/massQueueProgress";
import {
  canAsk, dismissals, groupSummary, held, HIDE_AFTER_MS, INITIAL_UNSEND, unsendReducer, type UnsendAction, type UnsendState,
} from "./massSendingCardState";

const run = (actions: UnsendAction[]): UnsendState => actions.reduce(unsendReducer, INITIAL_UNSEND);
const q = (queueId: number, over: Partial<MassQueueSending> = {}): MassQueueSending => ({
  queueId, accountId: "a", total: 1, startedAt: 0, done: false, ...over,
});

describe("unsendReducer", () => {
  it.each<[string, UnsendAction[], { asking: number | null; pending: number[]; errors: [number, string][] }]>([
    ["asked holds the confirm", [{ type: "asked", queueId: 1 }], { asking: 1, pending: [], errors: [] }],
    ["second ask while one is open is ignored", [{ type: "asked", queueId: 1 }, { type: "asked", queueId: 2 }],
      { asking: 1, pending: [], errors: [] }],
    ["declined frees the confirm", [{ type: "asked", queueId: 1 }, { type: "declined", queueId: 1, at: 5 }],
      { asking: null, pending: [], errors: [] }],
    ["started moves to pending", [{ type: "asked", queueId: 1 }, { type: "started", queueId: 1 }],
      { asking: null, pending: [1], errors: [] }],
    ["failed keeps the error", [{ type: "asked", queueId: 1 }, { type: "started", queueId: 1 },
      { type: "failed", queueId: 1, message: "no", at: 5 }], { asking: null, pending: [], errors: [[1, "no"]] }],
    ["asking again clears the old error", [{ type: "started", queueId: 1 }, { type: "failed", queueId: 1, message: "no", at: 5 },
      { type: "asked", queueId: 1 }], { asking: 1, pending: [], errors: [] }],
    ["succeeded clears pending", [{ type: "started", queueId: 1 }, { type: "succeeded", queueId: 1 }],
      { asking: null, pending: [], errors: [] }],
    ["ask on a pending queue is ignored", [{ type: "started", queueId: 1 }, { type: "asked", queueId: 1 }],
      { asking: null, pending: [1], errors: [] }],
  ])("%s", (_name, actions, want) => {
    const s = run(actions);
    expect({ asking: s.asking, pending: [...s.pending], errors: [...s.errors] }).toEqual(want);
  });

  it("held / canAsk", () => {
    const asking = run([{ type: "asked", queueId: 1 }]);
    expect(held(asking, 1)).toBe(true);
    expect(held(asking, 2)).toBe(false);
    expect(canAsk(asking, 2)).toBe(false);
    const pending = run([{ type: "started", queueId: 1 }]);
    expect(held(pending, 1)).toBe(true);
    expect(canAsk(pending, 1)).toBe(false);
    expect(canAsk(pending, 2)).toBe(true);
    expect(held(INITIAL_UNSEND, 1)).toBe(false);
  });
});

describe("dismissals", () => {
  it.each<[string, MassQueueSending[], UnsendAction[], number, { queueId: number; inMs: number }[]]>([
    ["in-progress queues never dismiss", [q(1)], [], 0, []],
    ["done queue hides HIDE_AFTER_MS after doneAt", [q(1, { done: true, doneAt: 100 })], [], 100,
      [{ queueId: 1, inMs: HIDE_AFTER_MS }]],
    ["overdue clamps to 0", [q(1, { done: true, doneAt: 0 })], [], HIDE_AFTER_MS + 5, [{ queueId: 1, inMs: 0 }]],
    ["every done queue gets a timer, past any display cap", [1, 2, 3, 4, 5].map((n) => q(n, { done: true, doneAt: 0 })), [], 0,
      [1, 2, 3, 4, 5].map((queueId) => ({ queueId, inMs: HIDE_AFTER_MS }))],
    ["confirming queue is held", [q(1, { done: true, doneAt: 0 })], [{ type: "asked", queueId: 1 }], 0, []],
    ["pending queue is held", [q(1, { done: true, doneAt: 0 })], [{ type: "started", queueId: 1 }], 0, []],
    ["declined restarts the full delay", [q(1, { done: true, doneAt: 0 })],
      [{ type: "asked", queueId: 1 }, { type: "declined", queueId: 1, at: 30_000 }], 30_000, [{ queueId: 1, inMs: HIDE_AFTER_MS }]],
    ["failed restarts the full delay", [q(1, { done: true, doneAt: 0 })],
      [{ type: "started", queueId: 1 }, { type: "failed", queueId: 1, message: "x", at: 30_000 }], 30_000,
      [{ queueId: 1, inMs: HIDE_AFTER_MS }]],
  ])("%s", (_name, sending, actions, now, want) => {
    expect(dismissals(sending, run(actions), now)).toEqual(want);
  });
});

describe("expanded", () => {
  it.each<[string, UnsendAction[], boolean]>([
    ["toggled opens", [{ type: "toggled" }], true],
    ["toggled twice closes", [{ type: "toggled" }, { type: "toggled" }], false],
    ["collapsed closes", [{ type: "toggled" }, { type: "collapsed" }], false],
    ["collapsed while asking keeps it open", [{ type: "toggled" }, { type: "asked", queueId: 1 }, { type: "collapsed" }], true],
    ["toggled while asking is ignored", [{ type: "toggled" }, { type: "asked", queueId: 1 }, { type: "toggled" }], true],
    ["group dissolving closes it, even while asking", [{ type: "toggled" }, { type: "asked", queueId: 1 }, { type: "ungrouped" }], false],
    ["collapsed after the confirm closes", [{ type: "toggled" }, { type: "asked", queueId: 1 }, { type: "declined", queueId: 1, at: 1 }, { type: "collapsed" }], false],
  ])("%s", (_name, actions, want) => {
    expect(run(actions).expanded).toBe(want);
  });

  it("collapsed when already closed returns the same state", () => {
    expect(unsendReducer(INITIAL_UNSEND, { type: "collapsed" })).toBe(INITIAL_UNSEND);
  });
});

describe("groupSummary", () => {
  it.each<[string, MassQueueSending[], { headline: string; subline: string }]>([
    ["all sending, totals known", [q(1, { total: 3 }), q(2, { total: 4 })], { headline: "2 messages sending", subline: "7 people · In progress…" }],
    ["all sending, no totals", [q(1, { total: null }), q(2, { total: null })], { headline: "2 messages sending", subline: "In progress…" }],
    ["all sent, totals known", [q(1, { done: true, total: 2 }), q(2, { done: true, total: 5 })], { headline: "2 messages sent", subline: "7 people · Sent" }],
    ["all sent, no totals", [q(1, { done: true, total: null }), q(2, { done: true, total: null })], { headline: "2 messages sent", subline: "Sent" }],
    ["mixed", [q(1), q(2, { done: true }), q(3, { done: true })], { headline: "3 mass messages", subline: "1 in progress · 2 sent" }],
  ])("%s", (_name, sending, want) => {
    expect(groupSummary(sending)).toEqual(want);
  });
});
