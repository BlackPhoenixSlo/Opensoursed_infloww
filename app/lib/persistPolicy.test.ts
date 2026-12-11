import { describe, expect, it } from "vitest";
import { dehydrate, QueryClient, type DehydratedState } from "@tanstack/react-query";

import { HEAD_MAX_AGE_MS, PERSIST_MAX_HEADS, snapshotOptions, trimRestored } from "@/lib/persistPolicy";
import type { OFMessage } from "@/lib/relay";

const msg = (id: number, head = false) =>
  ({ id, text: "", fromUser: { id: 1 }, createdAt: "2026-12-10T10:00:00.000Z", media: [], ...(head ? { _head: true } : {}) });
const partial = { messages: [], limit: 1, next_before_id: null, partial: true };
const full = { messages: [], limit: 30, next_before_id: null };
const save = (qc: QueryClient, now: number): DehydratedState =>
  JSON.parse(JSON.stringify(dehydrate(qc, snapshotOptions(qc.getQueryCache(), () => now, now))));

describe("snapshotOptions", () => {
  it("saves a thread without its head rows and skips a thread of only head rows", () => {
    const qc = new QueryClient();
    qc.setQueryData(["messages", "a", 1], [msg(10), msg(11, true)]);
    qc.setQueryData(["messages", "a", 2], [msg(20, true)]);
    const threads = save(qc, Date.now()).queries.filter((q) => q.queryKey[0] === "messages");
    expect(threads.map((q) => [q.queryKey[2], (q.state.data as OFMessage[]).map((m) => m.id)])).toEqual([[1, [10]]]);
  });

  it("keeps the newest PERSIST_MAX_HEADS partial seeds younger than HEAD_MAX_AGE_MS, never a full seed", () => {
    const qc = new QueryClient();
    const now = Date.now();
    for (let i = 0; i < PERSIST_MAX_HEADS + 2; i++) {
      qc.setQueryData(["messages-local-seed", "a", i, 30], partial, { updatedAt: now - i * 1000 });
    }
    qc.setQueryData(["messages-local-seed", "a", "old", 30], partial, { updatedAt: now - HEAD_MAX_AGE_MS - 1 });
    qc.setQueryData(["messages-local-seed", "a", "full", 30], full, { updatedAt: now });
    const fans = save(qc, now).queries.map((q) => q.queryKey[2]);
    expect(fans.sort()).toEqual(Array.from({ length: PERSIST_MAX_HEADS }, (_, i) => i).sort());
  });

  it("saves no optimistic bubble and no temp id: the outbox re-adopts queued and failed sends after reload", () => {
    const qc = new QueryClient();
    qc.setQueryData(["messages", "a", 1], [
      msg(10),
      { ...msg(11), _tempId: -1, _pending: false },
      { ...msg(-2), _tempId: -2, _pending: true },
      { ...msg(-3), _tempId: -3, _failed: true, _pending: false },
      msg(-4),
    ]);
    const thread = save(qc, Date.now()).queries.find((q) => q.queryKey[0] === "messages")!.state.data as OFMessage[];
    expect(thread.map((m) => [m.id, m._tempId])).toEqual([[10, undefined], [11, undefined]]);
  });

  it("strips temp markers from chat-list previews, keeping a failed preview's not-sent state", () => {
    const qc = new QueryClient();
    const row = (fan: number, lm: object) => ({ withUser: { id: fan }, lastMessage: { id: -1, text: "hi", ...lm } });
    qc.setQueryData(["chats", "a"], {
      pages: [{ rows: [row(1, { _tempId: -1, _sendState: "pending" }), row(2, { _tempId: -2, _sendState: "failed" }), row(3, {})] }],
      pageParams: [0],
    });
    const data = save(qc, Date.now()).queries.find((q) => q.queryKey[0] === "chats")!.state.data as {
      pages: Array<{ rows: Array<{ lastMessage: Record<string, unknown> }> }>;
    };
    expect(data.pages[0].rows.map((r) => [r.lastMessage._tempId, r.lastMessage._sendState])).toEqual([
      [undefined, undefined], [undefined, "failed"], [undefined, undefined],
    ]);
  });
});

describe("trimRestored", () => {
  it("strips head rows from restored threads, drops head-only threads and expired partial seeds", () => {
    const qc = new QueryClient();
    const now = Date.now();
    qc.setQueryData(["messages", "a", 1], [msg(10), msg(11, true)]);
    qc.setQueryData(["messages", "a", 2], [msg(20, true)]);
    qc.setQueryData(["messages-local-seed", "a", "fresh", 30], partial, { updatedAt: now });
    qc.setQueryData(["messages-local-seed", "a", "old", 30], partial, { updatedAt: now - HEAD_MAX_AGE_MS - 1 });
    qc.setQueryData(["messages-local-seed", "a", "full", 30], full, { updatedAt: now - HEAD_MAX_AGE_MS - 1 });
    trimRestored(qc, now);
    expect(qc.getQueryData<OFMessage[]>(["messages", "a", 1])?.map((m) => m.id)).toEqual([10]);
    expect(qc.getQueryData(["messages", "a", 2])).toBeUndefined();
    expect(qc.getQueryData(["messages-local-seed", "a", "fresh", 30])).toBeDefined();
    expect(qc.getQueryData(["messages-local-seed", "a", "old", 30])).toBeUndefined();
    expect(qc.getQueryData(["messages-local-seed", "a", "full", 30])).toBeDefined();
  });

  it("drops optimistic bubbles and temp ids an older snapshot carried, so a fresh temp id cannot collide", () => {
    const qc = new QueryClient();
    qc.setQueryData(["messages", "a", 1], [msg(10), { ...msg(11), _tempId: -1 }, { ...msg(-2), _tempId: -2, _pending: true }, msg(-3)]);
    trimRestored(qc);
    expect(qc.getQueryData<OFMessage[]>(["messages", "a", 1])?.map((m) => [m.id, m._tempId])).toEqual([[10, undefined], [11, undefined]]);
  });
});
