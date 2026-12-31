import { describe, expect, it } from "vitest";
import { dehydrate, QueryClient, type DehydratedState } from "@tanstack/react-query";

import { PER_QUERY_MAX_IDLE_MS, PERSIST_MAX_CHAT_ROWS, shouldPersistKey, snapshotOptions } from "@/lib/persistPolicy";

const save = (qc: QueryClient, now: number, usedAt = () => now): DehydratedState =>
  JSON.parse(JSON.stringify(dehydrate(qc, snapshotOptions(usedAt, now))));

const msg = (id: number) => ({
  id, text: "x".repeat(200), fromUser: { id: 1 }, createdAt: "2026-12-10T10:00:00.000Z",
  media: [{ id, type: "photo", src: `https://cdn.example/${id}/${"p".repeat(300)}.jpg` }],
});
const row = (fan: number, lm: object = {}) => ({ withUser: { id: fan, name: `Fan ${fan}` }, lastMessage: { id: fan, text: "hi", ...lm } });

function heavyCache(): QueryClient {
  const qc = new QueryClient();
  for (let t = 0; t < 30; t++) {
    qc.setQueryData(["messages", "a", t], Array.from({ length: 100 }, (_, i) => msg(t * 1000 + i)));
    qc.setQueryData(["messages-local-seed", "a", t], { messages: [msg(t)], limit: 1, next_before_id: null, partial: true });
  }
  for (let f = 0; f < 200; f++) {
    qc.setQueryData(["fan", "a", f], { id: f, name: `Fan ${f}`, about: "a".repeat(500) });
    qc.setQueryData(["of-user", "a", f], { id: f, avatar: "v".repeat(300) });
    qc.setQueryData(["fan-chat-media", "a", f], { list: [msg(f)] });
  }
  qc.setQueryData(["vault-lists", "a"], { list: Array.from({ length: 200 }, (_, i) => msg(i)) });
  qc.setQueryData(["chats", "a"], {
    pages: Array.from({ length: 8 }, (_, p) => ({ rows: Array.from({ length: 25 }, (_, i) => row(p * 25 + i)) })),
    pageParams: Array.from({ length: 8 }, (_, p) => p * 25),
  });
  qc.setQueryData(["accounts"], [{ id: "a", name: "me" }]);
  return qc;
}

describe("snapshotOptions", () => {
  it("a 30-thread, 200-fan cache saves only the chat list's first page and the small chrome keys", () => {
    const snap = save(heavyCache(), Date.now());
    expect(snap.queries.map((q) => q.queryKey[0]).sort()).toEqual(["accounts", "chats"]);
    const chats = snap.queries.find((q) => q.queryKey[0] === "chats")!.state.data as { pages: unknown[]; pageParams: unknown[] };
    expect(chats.pages).toHaveLength(1);
    expect(chats.pageParams).toEqual([0]);
    expect(JSON.stringify(snap).length).toBeLessThan(10_000);
  });

  it.each([
    ["messages", "a", 1], ["messages-local-seed", "a", 1], ["of-user", "a", 1], ["fan", "a", 1], ["fan-chat-media", "a", 1],
    ["vault-lists", "a"], ["vault-history", "a"], ["wall-media", "a"], ["last-purchases", "a", 1],
  ])("never saves %s", (...key) => {
    expect(shouldPersistKey(key)).toBe(false);
  });

  it("caps the first chat page at PERSIST_MAX_CHAT_ROWS rows and marks only cut pages truncated", () => {
    const qc = new QueryClient();
    qc.setQueryData(["chats", "a"], { pages: [{ rows: Array.from({ length: 80 }, (_, i) => row(i)) }], pageParams: [0] });
    qc.setQueryData(["chats", "b"], { pages: [{ rows: Array.from({ length: PERSIST_MAX_CHAT_ROWS }, (_, i) => row(i)) }], pageParams: [0] });
    const snap = save(qc, Date.now());
    const cut = snap.queries.find((q) => q.queryKey[1] === "a")!.state.data as { pages: Array<{ rows: unknown[]; truncated?: boolean }> };
    const exact = snap.queries.find((q) => q.queryKey[1] === "b")!.state.data as { pages: Array<{ rows: unknown[]; truncated?: boolean }> };
    expect(cut.pages[0].rows).toHaveLength(PERSIST_MAX_CHAT_ROWS);
    expect(cut.pages[0].truncated).toBe(true);
    expect(exact.pages[0].rows).toHaveLength(PERSIST_MAX_CHAT_ROWS);
    expect(exact.pages[0].truncated).toBeUndefined();

    const again = new QueryClient();
    again.setQueryData(["chats", "a"], cut);
    const resaved = save(again, Date.now()).queries[0].state.data as { pages: Array<{ rows: unknown[]; truncated?: boolean }> };
    expect(resaved.pages[0].truncated).toBe(true);
  });

  it("drops a key unused for PER_QUERY_MAX_IDLE_MS", () => {
    const qc = new QueryClient();
    const now = Date.now();
    qc.setQueryData(["accounts"], [{ id: "a" }]);
    expect(save(qc, now, () => now - PER_QUERY_MAX_IDLE_MS + 1).queries).toHaveLength(1);
    expect(save(qc, now, () => now - PER_QUERY_MAX_IDLE_MS).queries).toHaveLength(0);
  });

  it("saves a not-confirmed chat-list preview without its text, media, price or message id", () => {
    const qc = new QueryClient();
    qc.setQueryData(["chats", "a"], {
      pages: [{ rows: [{ withUser: { id: 1 }, lastMessage: { id: 77, text: "hi", fromUser: { id: 9 }, mediaCount: 2, price: 5, isFree: false, _sendState: "uncertain" } }] }],
      pageParams: [0],
    });
    const data = save(qc, Date.now()).queries.find((q) => q.queryKey[0] === "chats")!.state.data as {
      pages: Array<{ rows: Array<{ lastMessage: Record<string, unknown> }> }>;
    };
    expect(data.pages[0].rows[0].lastMessage).toEqual({ id: 0, text: "", fromUser: { id: 9 }, mediaCount: 0, price: 0, isFree: true, _sendState: "uncertain" });
  });

  it("strips temp markers from chat-list previews, keeping a failed preview's not-sent state", () => {
    const qc = new QueryClient();
    qc.setQueryData(["chats", "a"], {
      pages: [{ rows: [row(1, { id: -1, _tempId: -1, _sendState: "pending" }), row(2, { id: -2, _tempId: -2, _sendState: "failed" }), row(3)] }],
      pageParams: [0],
    });
    const data = save(qc, Date.now()).queries.find((q) => q.queryKey[0] === "chats")!.state.data as {
      pages: Array<{ rows: Array<{ lastMessage: Record<string, unknown> }> }>;
    };
    expect(data.pages[0].rows.map((r) => [r.lastMessage._tempId, r.lastMessage._sendState])).toEqual([
      [undefined, undefined], [undefined, "failed"], [undefined, undefined],
    ]);
  });

  it("persists dashboard employee sales and all-Creators referrals only", () => {
    expect(shouldPersistKey(["dashboard", "per-employee", "daily", "u1", "2026-12-21", "2026-12-27", "UTC"])).toBe(true);
    expect(shouldPersistKey(["stats", "referrals", "u1", "2026-12-21", "2026-12-27", null])).toBe(true);
    expect(shouldPersistKey(["stats", "referrals", "u1", "2026-12-21", "2026-12-27", "111"])).toBe(false);
    expect(shouldPersistKey(["stats", "referrals", "u1", "2026-12-21", "2026-12-27", "111,221"])).toBe(false);
  });

  it.each([
    [["dashboard", "revenue-by-kind", "anon", "2026-12-21", "2026-12-27"]],
    [["dashboard", "per-employee", "daily", "anon", "2026-12-21", "2026-12-27", "UTC"]],
    [["stats", "referrals", "anon", "2026-12-21", "2026-12-27", null]],
  ])("never saves a read keyed by the anon fallback principal: %j", (key) => {
    expect(shouldPersistKey(key)).toBe(false);
  });
});
