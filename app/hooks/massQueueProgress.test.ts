import { describe, expect, it } from "vitest";

import {
  ENDED_MS, INITIAL_PROGRESS, massQueueProgressReducer, queueFrameAction, sendingList, STALE_MS, TTL_MS,
  type Action, type QueueProgress,
} from "./massQueueProgress";

const run = (actions: Action[], from: QueueProgress = INITIAL_PROGRESS) => actions.reduce(massQueueProgressReducer, from);
const seed = (queueId: number, at = 0, accountId = "a1"): Action => ({ type: "seeded", queueId, accountId, at });
const upd = (id: number, total?: number, at = 0, accountId = "a1"): Action =>
  ({ type: "updated", frame: { id, total }, accountId, at });
const fin = (id: number, total?: number, at = 0, accountId = "a1"): Action =>
  ({ type: "finished", frame: { id, total }, accountId, at });
const cancel = (queueId: number, at = 0): Action => ({ type: "canceled", queueId, at });

describe("massQueueProgressReducer", () => {
  it.each<[string, Action[], ReturnType<typeof sendingList>]>([
    ["seed lists the queue with unknown count", [seed(7, 5)],
      [{ queueId: 7, accountId: "a1", total: null, startedAt: 5, done: false }]],
    ["first update total -1 is unknown count", [upd(7, -1, 5)],
      [{ queueId: 7, accountId: "a1", total: null, startedAt: 5, done: false }]],
    ["missing total is unknown count", [upd(7, undefined, 5)],
      [{ queueId: 7, accountId: "a1", total: null, startedAt: 5, done: false }]],
    ["zero total is unknown count", [upd(7, 0, 5)],
      [{ queueId: 7, accountId: "a1", total: null, startedAt: 5, done: false }]],
    ["unknown then known total fills it", [upd(7, -1, 5), upd(7, 23, 9)],
      [{ queueId: 7, accountId: "a1", total: 23, startedAt: 5, done: false }]],
    ["largest update total wins", [upd(7, 23, 5), upd(7, 4, 9)],
      [{ queueId: 7, accountId: "a1", total: 23, startedAt: 5, done: false }]],
    ["seed then update keeps seed startedAt", [seed(7, 5), upd(7, -1, 9)],
      [{ queueId: 7, accountId: "a1", total: null, startedAt: 5, done: false }]],
    ["second seed never moves startedAt", [seed(7, 5), seed(7, 9)],
      [{ queueId: 7, accountId: "a1", total: null, startedAt: 5, done: false }]],
    ["finish marks done and keeps it", [upd(7, 23, 5), fin(7, 23, 9)],
      [{ queueId: 7, accountId: "a1", total: 23, startedAt: 5, done: true, doneAt: 9 }]],
    ["finish total beats update total", [upd(7, 30, 5), fin(7, 23, 9)],
      [{ queueId: 7, accountId: "a1", total: 23, startedAt: 5, done: true, doneAt: 9 }]],
    ["finish without total keeps update total", [upd(7, 23, 5), fin(7, -1, 9)],
      [{ queueId: 7, accountId: "a1", total: 23, startedAt: 5, done: true, doneAt: 9 }]],
    ["finish of an unseen queue adds nothing", [fin(7, 23, 9)], []],
    ["update after done does not reopen it", [upd(7, 23, 5), fin(7, 23, 9), upd(7, 40, 10)],
      [{ queueId: 7, accountId: "a1", total: 23, startedAt: 5, done: true, doneAt: 9 }]],
    ["cancel drops", [upd(7, 23, 5), upd(8, 3, 5), cancel(7, 9)],
      [{ queueId: 8, accountId: "a1", total: 3, startedAt: 5, done: false }]],
    ["clear all drops everything", [upd(7, 1), seed(8), upd(9, 2, 0, "b1"), { type: "cleared", accounts: null }], []],
    ["clear by account keeps others", [upd(7, 1), upd(9, 2, 0, "b1"), { type: "cleared", accounts: ["a1"] }],
      [{ queueId: 9, accountId: "b1", total: 2, startedAt: 0, done: false }]],
    ["dismiss removes a done entry", [upd(7, 1), fin(7, 1, 2), { type: "dismissed", queueId: 7 }], []],
    ["dismiss keeps an in-flight entry", [upd(7, 1), { type: "dismissed", queueId: 7 }],
      [{ queueId: 7, accountId: "a1", total: 1, startedAt: 0, done: false }]],
    ["seed right after finish+dismiss is ignored (no zombie)",
      [upd(7, 1), fin(7, 1, 10), { type: "dismissed", queueId: 7 }, seed(7, 10 + ENDED_MS - 1)], []],
    ["seed right after cancel is ignored", [seed(7), cancel(7, 10), seed(7, 20)], []],
    ["seed of a finished id long after is a new send", [fin(7, 1, 10), seed(7, 10 + ENDED_MS)],
      [{ queueId: 7, accountId: "a1", total: null, startedAt: 10 + ENDED_MS, done: false }]],
    ["update right after cancel is ignored", [upd(7, 1), cancel(7, 10), upd(7, 1, 20)], []],
    ["seed-only entry expires after TTL", [seed(7, 0), { type: "expired", at: TTL_MS }], []],
    ["seed-only entry kept before TTL", [seed(7, 0), { type: "expired", at: TTL_MS - 1 }],
      [{ queueId: 7, accountId: "a1", total: null, startedAt: 0, done: false }]],
    ["framed entry kept past seed TTL", [seed(7, 0), upd(7, 3, 1), { type: "expired", at: STALE_MS - 1 }],
      [{ queueId: 7, accountId: "a1", total: 3, startedAt: 0, done: false }]],
    ["framed entry with lost finish expires after STALE_MS", [upd(7, 3, 0), { type: "expired", at: STALE_MS }], []],
    ["scope change drops out-of-scope queues", [upd(7, 1), upd(9, 2, 0, "b1"), fin(9, 2, 1, "b1"), { type: "scoped", accounts: ["b1"] }],
      [{ queueId: 9, accountId: "b1", total: 2, startedAt: 0, done: true, doneAt: 1 }]],
    ["done entry expires TTL after doneAt", [upd(7, 3), fin(7, 3, 5), { type: "expired", at: 5 + TTL_MS }], []],
  ])("%s", (_name, actions, want) => {
    expect(sendingList(run(actions))).toEqual(want);
  });

  it.each<[string, Action[], Action]>([
    ["repeat seed", [seed(7, 5)], seed(7, 9)],
    ["same update", [upd(7, 23, 5)], upd(7, 23, 9)],
    ["lower update total", [upd(7, 23, 5)], upd(7, 4, 9)],
    ["clear with nothing matching", [upd(7, 1)], { type: "cleared", accounts: ["b1"] }],
    ["dismiss unknown", [upd(7, 1)], { type: "dismissed", queueId: 99 }],
    ["dismiss in-flight", [upd(7, 1)], { type: "dismissed", queueId: 7 }],
    ["expired with nothing due", [upd(7, 1)], { type: "expired", at: 1 }],
    ["zombie seed", [fin(7, 1, 10)], seed(7, 11)],
    ["scope covering every queue", [upd(7, 1), upd(9, 2, 0, "b1")], { type: "scoped", accounts: ["a1", "b1"] }],
  ])("no-op returns the same state: %s", (_name, before, action) => {
    const s = run(before);
    expect(massQueueProgressReducer(s, action)).toBe(s);
  });
});

describe("queueFrameAction", () => {
  const scope = ["a1"];
  it.each<[string, string, Record<string, unknown>, Action | null]>([
    ["update in scope", "chat_queue_update", { __account_id: "a1", chat_queue_update: { id: 7, total: -1, pending: 3 } },
      { type: "updated", frame: { id: 7, total: -1 }, accountId: "a1", at: 42 }],
    ["canceled update", "chat_queue_update", { __account_id: "a1", chat_queue_update: { id: 7, isCanceled: true } },
      { type: "canceled", queueId: 7, at: 42 }],
    ["canceled finish", "chat_queue_finish", { __account_id: "a1", chat_queue_finish: { id: 7, total: 23, isCanceled: true } },
      { type: "canceled", queueId: 7, at: 42 }],
    ["finish in scope", "chat_queue_finish", { __account_id: "a1", chat_queue_finish: { id: 7, total: 23 } },
      { type: "finished", frame: { id: 7, total: 23 }, accountId: "a1", at: 42 }],
    ["out-of-scope account ignored", "chat_queue_update", { __account_id: "b9", chat_queue_update: { id: 7, total: 3 } }, null],
    ["missing account ignored", "chat_queue_update", { chat_queue_update: { id: 7 } }, null],
    ["non-numeric id ignored", "chat_queue_finish", { __account_id: "a1", chat_queue_finish: { id: "7" } }, null],
    ["missing frame ignored", "chat_queue_update", { __account_id: "a1" }, null],
  ])("%s", (_name, kind, env, want) => {
    expect(queueFrameAction(env, kind as "chat_queue_update" | "chat_queue_finish", scope, 42)).toEqual(want);
  });
});
