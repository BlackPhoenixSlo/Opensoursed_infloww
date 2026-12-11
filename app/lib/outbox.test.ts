import { describe, expect, it } from "vitest";

import {
  canEnqueue, canFlush, classifyAnswer, EMPTY_OUTBOX, MAX_AGE_MS, nextToFlush, outboxReducer, PENDING_WAIT_MS, waitsBehind,
  type Action, type Answer, type Outbox, type OutboxRow, type Outcome, type RowStatus,
} from "./outbox";

const READY: Outbox = { ...EMPTY_OUTBOX, principal: "u1@ag" };
const run = (actions: Action[], from: Outbox = READY) => actions.reduce(outboxReducer, from);
const enqueue = (opId: string, fan = "a/1", at = 0, extra: { uploading?: boolean } = {}): Action =>
  ({ type: "enqueue", opId, fan, at, cell: "c1", ...extra });
const as = (principal: string): Action => ({ type: "principal", principal });
const reloaded = (row: Partial<OutboxRow>): Action => ({
  type: "load",
  rows: [{ opId: "x", fan: "a/1", principal: "u1@ag", createdAt: 0, status: "queued", ...row }],
});
const answer = (opId: string, a: Answer, at = 1000): Action => ({ type: "answer", opId, answer: a, at });
const status = (s: Outbox, opId: string): RowStatus | undefined => s.rows.find((r) => r.opId === opId)?.status;
const transport: Answer = { status: null };
const paused: Answer = { status: 503, error: "writes_paused" };
const flush = (opId: string, now = 10, cell = "c1"): Action => ({ type: "flush", opId, now, cell });

describe("classifyAnswer", () => {
  it.each<[string, Answer, Outcome]>([
    ["200 → sent", { status: 200 }, "sent"],
    ["transport error → queue", transport, "queue"],
    ["bare 502 → queue", { status: 502 }, "queue"],
    ["bare 503 → queue", { status: 503 }, "queue"],
    ["bare 504 → queue", { status: 504 }, "queue"],
    ["503 writes_paused → queue", { status: 503, error: "writes_paused" }, "queue"],
    ["409 cell_held → queue", { status: 409, error: "cell_held" }, "queue"],
    ["409 op_pending → wait", { status: 409, error: "op_pending" }, "wait"],
    ["409 op_conflict → check chat", { status: 409, error: "op_conflict" }, "check-chat"],
    ["409 op_uncertain → check chat", { status: 409, error: "op_uncertain" }, "check-chat"],
    ["502 with OF detail → not sent", { status: 502, error: "upstream", relay: true }, "not-sent"],
    ["503 claim_failed → not sent", { status: 503, error: "claim_failed", relay: true }, "not-sent"],
    ["504 relay detail without error → not sent", { status: 504, relay: true }, "not-sent"],
    ["503 signed_pool_busy → queue", { status: 503, error: "signed_pool_busy", relay: true }, "queue"],
    ["503 session_retired → queue", { status: 503, error: "session_retired", relay: true }, "queue"],
    ["409 fan_held → not sent", { status: 409, error: "fan_held" }, "not-sent"],
    ["400 → not sent", { status: 400 }, "not-sent"],
    ["bare 500 → check chat", { status: 500 }, "check-chat"],
    ["uncertain bare 502 → check chat", { status: 502, uncertain: true }, "check-chat"],
    ["uncertain bare 504 → check chat", { status: 504, uncertain: true }, "check-chat"],
    ["uncertain with OF detail → check chat", { status: 502, error: "upstream", uncertain: true }, "check-chat"],
  ])("%s", (_name, a, want) => {
    expect(classifyAnswer(a)).toBe(want);
  });
});

describe("outboxReducer", () => {
  it("principal unknown → outbox stays off, nothing queued", () => {
    const from = { ...READY, principal: null };
    expect(canEnqueue(from, "x")).toBe(false);
    expect(run([enqueue("x")], from)).toBe(from);
  });

  it("canEnqueue: ready outbox yes, duplicate opId no", () => {
    expect(canEnqueue(READY, "x")).toBe(true);
    expect(canEnqueue(run([enqueue("x")], READY), "x")).toBe(false);
  });

  it.each<[string, Action[], RowStatus]>([
    ["fresh send goes straight out", [enqueue("x")], "flushing"],
    ["fresh upload waits for its files", [enqueue("x", "a/1", 0, { uploading: true })], "uploading"],
    ["held send waits for its turn", [{ type: "enqueue", opId: "x", fan: "a/1", at: 0, cell: "c1", held: true }], "queued"],
    ["upload done → queued", [enqueue("x", "a/1", 0, { uploading: true }), { type: "uploaded", opId: "x", at: 5 }], "queued"],
    ["upload failed → attach again", [enqueue("x", "a/1", 0, { uploading: true }), { type: "upload-failed", opId: "x" }], "attach-again"],
    ["upload-failed on a sent row is ignored", [enqueue("x"), answer("x", { status: 200 }), { type: "upload-failed", opId: "x" }], "sent"],
    ["200 → sent", [enqueue("x"), answer("x", { status: 200 })], "sent"],
    ["transport → queued", [enqueue("x"), answer("x", transport)], "queued"],
    ["bare 502 → queued", [enqueue("x"), answer("x", { status: 502 })], "queued"],
    ["bare 503 → queued", [enqueue("x"), answer("x", { status: 503 })], "queued"],
    ["bare 504 → queued", [enqueue("x"), answer("x", { status: 504 })], "queued"],
    ["writes_paused → queued", [enqueue("x"), answer("x", { status: 503, error: "writes_paused" })], "queued"],
    ["cell_held → queued", [enqueue("x"), answer("x", { status: 409, error: "cell_held" })], "queued"],
    ["op_pending → pending-wait", [enqueue("x"), answer("x", { status: 409, error: "op_pending" })], "pending-wait"],
    ["op_conflict → check chat", [enqueue("x"), answer("x", { status: 409, error: "op_conflict" })], "check-chat"],
    ["op_uncertain → check chat", [enqueue("x"), answer("x", { status: 409, error: "op_uncertain" })], "check-chat"],
    ["other refusal → not sent", [enqueue("x"), answer("x", { status: 400 })], "not-sent"],
    ["uncertain 502 → check chat, never queued", [enqueue("x"), answer("x", { status: 502, uncertain: true })], "check-chat"],
    ["replay of queued row → flushing", [enqueue("x"), answer("x", transport), flush("x")], "flushing"],
    ["replay of other principal's row refused, row left alone", [enqueue("x"), answer("x", paused), as("u2@ag"), flush("x")], "queued"],
    ["untried row, Creator moved Cell → replays to the new Cell", [enqueue("x"), answer("x", paused), flush("x", 10, "c2")], "flushing"],
    ["tried row, same Cell → replays", [enqueue("x"), answer("x", transport), flush("x", 10, "c1")], "flushing"],
    ["tried row, Creator moved Cell → check chat, never replayed", [enqueue("x"), answer("x", transport), flush("x", 10, "c2")], "check-chat"],
    ["tried row saved without a Cell → check chat", [reloaded({ tried: true }), flush("x", 10, "c1")], "check-chat"],
    ["refusal after a transport error → check chat, never retryable", [enqueue("x"), answer("x", transport), flush("x"), answer("x", { status: 409, error: "stale_cell_gen" })], "check-chat"],
    ["refusal after writes_paused → not sent", [enqueue("x"), answer("x", paused), flush("x"), answer("x", { status: 400 })], "not-sent"],
    ["replay past 10 min refused", [enqueue("x"), answer("x", transport), flush("x", MAX_AGE_MS + 1)], "queued"],
    ["replay before op_pending backoff refused",
      [enqueue("x"), answer("x", { status: 409, error: "op_pending" }, 1000), flush("x", 1000 + PENDING_WAIT_MS - 1)], "pending-wait"],
    ["replay after op_pending backoff → flushing",
      [enqueue("x"), answer("x", { status: 409, error: "op_pending" }, 1000), flush("x", 1000 + PENDING_WAIT_MS)], "flushing"],
    ["answer to a row not in flight is ignored", [enqueue("x"), answer("x", transport), answer("x", { status: 200 })], "queued"],
  ])("%s", (_name, actions, want) => {
    expect(status(run(actions), "x")).toBe(want);
  });

  it("op_conflict never mints a new opId", () => {
    const s = run([enqueue("x"), answer("x", { status: 409, error: "op_conflict" })]);
    expect(s.rows.map((r) => r.opId)).toEqual(["x"]);
  });

  it("op_pending waits before asking again", () => {
    const s = run([enqueue("x"), answer("x", { status: 409, error: "op_pending" }, 1000)]);
    expect(s.rows[0].waitUntil).toBe(1000 + PENDING_WAIT_MS);
    expect(nextToFlush(s, 1000 + PENDING_WAIT_MS - 1)).toBeNull();
    expect(nextToFlush(s, 1000 + PENDING_WAIT_MS)?.opId).toBe("x");
  });

  it.each<[string, Action[], RowStatus]>([
    ["queued at 10 min → still queued", [enqueue("x", "a/1", 0), answer("x", transport), { type: "age", now: MAX_AGE_MS }], "queued"],
    ["queued past 10 min, never reached a server → not sent", [enqueue("x", "a/1", 0), answer("x", paused), { type: "age", now: MAX_AGE_MS + 1 }], "not-sent"],
    ["queued past 10 min after a transport error → check chat", [enqueue("x", "a/1", 0), answer("x", transport), { type: "age", now: MAX_AGE_MS + 1 }], "check-chat"],
    ["queued past 10 min after a bare 502 → check chat", [enqueue("x", "a/1", 0), answer("x", { status: 502 }), { type: "age", now: MAX_AGE_MS + 1 }], "check-chat"],
    ["queued past 10 min, transport then writes_paused → check chat",
      [enqueue("x", "a/1", 0), answer("x", transport), flush("x"), answer("x", paused), { type: "age", now: MAX_AGE_MS + 1 }], "check-chat"],
    ["pending past 10 min → check chat",
      [enqueue("x", "a/1", 0), answer("x", { status: 409, error: "op_pending" }), { type: "age", now: MAX_AGE_MS + 1 }], "check-chat"],
    ["in flight is never aged", [enqueue("x", "a/1", 0), { type: "age", now: MAX_AGE_MS + 1 }], "flushing"],
    ["check chat stays check chat",
      [enqueue("x", "a/1", 0), answer("x", { status: 409, error: "op_conflict" }), { type: "age", now: MAX_AGE_MS + 1 }], "check-chat"],
  ])("age: %s", (_name, actions, want) => {
    expect(status(run(actions), "x")).toBe(want);
  });

  it.each<[string, Action[], RowStatus]>([
    ["queued row, same principal → replayable", [reloaded({}), as("u1@ag")], "queued"],
    ["queued row, other principal → left alone", [reloaded({}), as("u2@ag")], "queued"],
    ["pending row, other principal → left alone", [reloaded({ status: "pending-wait" }), as("u1@other")], "pending-wait"],
    ["in flight at reload → queued for replay", [reloaded({ status: "flushing" })], "queued"],
    ["in flight at reload, then aged out → check chat", [reloaded({ status: "flushing" }), { type: "age", now: MAX_AGE_MS + 1 }], "check-chat"],
    ["tried row, other principal → left alone", [reloaded({ tried: true }), as("u2@ag")], "queued"],
    ["in flight in a live tab → stays flushing", [{ ...reloaded({ status: "flushing" }), live: ["x"] } as Action], "flushing"],
    ["upload unfinished at reload → attach again", [reloaded({ status: "uploading" })], "attach-again"],
    ["upload still running in a live tab → stays uploading", [{ ...reloaded({ status: "uploading" }), live: ["x"] } as Action], "uploading"],
    ["sent row stays sent on principal change", [reloaded({ status: "sent" }), as("u2@ag")], "sent"],
    ["principal change mid-send, then 200 → sent", [enqueue("x"), as("u2@ag"), answer("x", { status: 200 })], "sent"],
    ["principal change mid-send, then writes_paused → queued for its own principal", [enqueue("x"), as("u2@ag"), answer("x", paused)], "queued"],
  ])("reload: %s", (_name, actions, want) => {
    expect(status(run(actions), "x")).toBe(want);
  });

  it("other principal's row loaded after the session is known → left alone", () => {
    expect(status(run([reloaded({ principal: "u2@ag" })]), "x")).toBe("queued");
  });

  it("after reload, another principal's row is never picked", () => {
    const loaded = run([reloaded({ status: "flushing" })], EMPTY_OUTBOX);
    expect(nextToFlush(run([as("u2@ag")], loaded), 10)).toBeNull();
    expect(nextToFlush(run([as("u1@ag")], loaded), 10)?.opId).toBe("x");
  });

  it("the move check records the Cell a replay went to", () => {
    const s = run([enqueue("x"), answer("x", paused), flush("x", 10, "c2")]);
    expect(s.rows[0].cell).toBe("c2");
  });
});

describe("per-fan order", () => {
  it.each<[string, Action[], Record<string, RowStatus>]>([
    ["new send waits behind a queued row", [enqueue("x"), answer("x", transport), enqueue("y", "a/1", 5)], { x: "queued", y: "queued" }],
    ["new send waits behind a pending row",
      [enqueue("x"), answer("x", { status: 409, error: "op_pending" }), enqueue("y", "a/1", 5)], { x: "pending-wait", y: "queued" }],
    ["other fan goes straight out", [enqueue("x"), answer("x", transport), enqueue("y", "a/2", 5)], { x: "queued", y: "flushing" }],
    ["in-flight send holds the next one", [enqueue("x"), enqueue("y", "a/1", 5)], { x: "flushing", y: "queued" }],
    ["stale flush of a later row refused", [enqueue("x"), answer("x", transport), enqueue("y", "a/1", 5), flush("y")], { x: "queued", y: "queued" }],
  ])("%s", (_name, actions, want) => {
    const s = run(actions);
    expect(Object.fromEntries(s.rows.map((r) => [r.opId, r.status]))).toEqual(want);
  });

  it("waitsBehind says whether a fan has a waiting row", () => {
    const s = run([enqueue("x"), answer("x", transport)]);
    expect([waitsBehind(s, "a/1"), waitsBehind(s, "a/2")]).toEqual([true, false]);
  });

  const queued = (opId: string, fan: string, at: number): Action[] => [enqueue(opId, fan, at), answer(opId, transport)];

  it.each<[string, Action[], string | null]>([
    ["empty → nothing", [], null],
    ["oldest across fans first", [...queued("b", "a/2", 20), ...queued("a", "a/1", 10)], "a"],
    ["per fan, oldest first", [...queued("a", "a/1", 10), enqueue("b", "a/1", 20)], "a"],
    ["fan with a row in flight is skipped",
      [...queued("a", "a/1", 10), enqueue("b", "a/1", 20), flush("a"), ...queued("c", "a/2", 30)], "c"],
    ["fan waiting on op_pending holds its later rows",
      [enqueue("a", "a/1", 10), answer("a", { status: 409, error: "op_pending" }, 10), enqueue("b", "a/1", 20)], null],
    ["terminal rows are not flushed", [enqueue("a", "a/1", 10), answer("a", { status: 409, error: "op_conflict" })], null],
    ["after check chat the fan's next row may go", [enqueue("a", "a/1", 10), answer("a", transport), enqueue("b", "a/1", 20),
      flush("a"), answer("a", { status: 409, error: "op_conflict" })], "b"],
    ["after an in-flight send lands the held row may go", [enqueue("a", "a/1", 10), enqueue("b", "a/1", 20), answer("a", { status: 200 })], "b"],
  ])("nextToFlush: %s", (_name, actions, want) => {
    expect(nextToFlush(run(actions), 10)?.opId ?? null).toBe(want);
  });

  it("fans the pass already skipped are not picked", () => {
    const s = run([...queued("a", "a/1", 10), ...queued("b", "a/2", 20)]);
    expect(nextToFlush(s, 30, new Set(["a/1"]))?.opId).toBe("b");
  });

  it("an expired row is never picked, even before age runs", () => {
    const s = run(queued("a", "a/1", 0));
    expect([nextToFlush(s, MAX_AGE_MS)?.opId, nextToFlush(s, MAX_AGE_MS + 1)]).toEqual(["a", null]);
    expect(canFlush(s, "a", MAX_AGE_MS + 1)).toBe(false);
  });
});
