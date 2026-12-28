import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { dehydrate, QueryClient } from "@tanstack/react-query";
import type { PersistedClient } from "@tanstack/react-query-persist-client";

import { PERSIST_MAX_CHAT_ROWS, shouldPersistKey, snapshotOptions } from "@/lib/persistPolicy";
import { createIdbPersister, HAS_CACHE_KEY, persistQueryClientLazily } from "@/lib/rqPersister";

const data = new Map<string, unknown>();
const puts: string[] = [];

function stubIndexedDB() {
  type Handler = (() => void) | null;
  const db = {
    onclose: null as Handler,
    createObjectStore: () => {},
    transaction() {
      const request = (run: () => unknown) => {
        const req = { result: undefined as unknown, error: null };
        queueMicrotask(() => { req.result = run(); tx.oncomplete?.(); });
        return req;
      };
      const tx = {
        oncomplete: null as Handler,
        onerror: null as Handler,
        onabort: null as Handler,
        error: null,
        objectStore: () => ({
          put: (v: unknown, k: string) => request(() => { puts.push(String(v)); data.set(k, v); }),
          get: (k: string) => request(() => data.get(k)),
          delete: (k: string) => request(() => { data.delete(k); }),
        }),
      };
      return tx;
    },
  };
  vi.stubGlobal("indexedDB", {
    open() {
      const req = { result: db, error: null, onupgradeneeded: null as Handler, onsuccess: null as Handler, onerror: null as Handler };
      queueMicrotask(() => { req.onupgradeneeded?.(); req.onsuccess?.(); });
      return req;
    },
  });
}

beforeAll(() => { stubIndexedDB(); vi.useFakeTimers(); });
afterAll(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
beforeEach(() => { data.clear(); puts.length = 0; window.localStorage.removeItem(HAS_CACHE_KEY); });

describe("NLW rqPersister diet and dedupe guards", () => {
  it("drops relay-refetchable bloat keys and filtered/search chats views", () => {
    for (const key of [
      ["saved-replies", "a"], ["chat-folders", "a"],
      ["of-profile", "a"], ["of-me", "a"], ["of-sub-counts", "a"],
      ["of-new-fans", "a"], ["of-notif-count", "a"],
      ["chats", "all", "a", "unread", null, null, 25],
      ["chats", "all", "a", null, "list-1", null, 25],
      ["chats", "all", "a", null, null, "alice", 25],
    ]) {
      expect(shouldPersistKey(key)).toBe(false);
    }
    expect(shouldPersistKey(["templates", "a"])).toBe(true);
    expect(shouldPersistKey(["chats", "all", "a", null, null, null, 25])).toBe(true);
    expect(PERSIST_MAX_CHAT_ROWS).toBeLessThanOrEqual(25);
  });

  it("slims persisted chat rows by >= 70% while keeping FanRow fields", () => {
    const qc = new QueryClient();
    const rawRow = (i: number) => ({
      id: i,
      __accountId: "acc-1",
      hasUnread: i % 2 === 0,
      unreadMessagesCount: i % 2,
      canGoToProfile: true,
      countPinnedMessages: 3,
      lastReadMessageId: 900 + i,
      withUser: {
        id: 1000 + i,
        name: `Fan ${i}`,
        username: `fan_${i}`,
        avatar: `https://cdn.example/av/${i}.jpg`,
        isBlocked: i === 0,
        lastSeen: "2026-12-10T09:59:00.000Z",
        avatarThumbs: { c50: "x".repeat(120), c144: "y".repeat(120) },
        header: "h".repeat(150),
        listsStates: [{ id: 1, name: "VIP", hasUser: true }, { id: 2, name: "Whales", hasUser: false }],
        subscribedByData: { price: 10, regularPrice: 10, subscribedAt: "2026-01-01" },
      },
      lastMessage: {
        id: 5000 + i,
        text: "hello ".repeat(80),
        createdAt: "2026-12-10T10:00:00.000Z",
        fromUser: { id: 1000 + i, name: `Fan ${i}`, avatar: "z".repeat(120), extra: "e".repeat(80) },
        media: [{ id: i, src: "m".repeat(150) }],
        mediaCount: 1,
        isFree: true,
      },
    });
    const full = { pages: [{ rows: Array.from({ length: 50 }, (_, i) => rawRow(i)), hasMore: true }], pageParams: [0] };
    qc.setQueryData(["chats", "all", "acc-1", null, null, null, 25], full);
    const dehydrated = dehydrate(qc, snapshotOptions(() => Date.now()));
    const snap = JSON.stringify(dehydrated);
    const fullBytes = JSON.stringify(full).length;
    expect(snap.length).toBeLessThan(fullBytes * 0.3);
    expect(snap).not.toContain("avatarThumbs");
    expect(snap).not.toContain("listsStates");
    expect(snap).not.toContain("subscribedByData");
    const first = (dehydrated.queries[0].state.data as { pages: [{ rows: Record<string, unknown>[] }] }).pages[0].rows[0];
    expect(first).toMatchObject({
      canGoToProfile: true,
      countPinnedMessages: 3,
      lastReadMessageId: 900,
      withUser: { id: 1000, isBlocked: true, lastSeen: "2026-12-10T09:59:00.000Z" },
      lastMessage: { fromUser: { id: 1000, name: "Fan 0" } },
    });
  });

  it("non-persisted queries do not trigger saves, identical snapshots are skipped, and warm saves skip localStorage.removeItem", async () => {
    const now = Date.now();
    const initial: PersistedClient = {
      timestamp: now,
      buster: "test",
      clientState: { queries: [{ queryKey: ["accounts"], queryHash: '["accounts"]', state: { data: [{ id: "a" }], dataUpdatedAt: now, status: "success" } } as never], mutations: [] },
    };
    data.set("cache", JSON.stringify(initial));

    const qc = new QueryClient();
    const persister = createIdbPersister();
    const [unsubscribe, restored] = persistQueryClientLazily({
      queryClient: qc,
      persister,
      buster: "test",
      dehydrateOptions: () => snapshotOptions(() => Date.now()),
      shouldPersistQueryKey: shouldPersistKey,
    });
    await restored;

    const remSpy = vi.spyOn(Storage.prototype, "removeItem");
    qc.setQueryData(["messages", "a", 1], [{ id: 1, text: "hi" }]);
    qc.setQueryData(["saved-replies", "a"], Array.from({ length: 100 }, (_, i) => ({ id: i, text: "r".repeat(200) })));
    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toHaveLength(0);

    qc.setQueryData(["accounts"], [{ id: "a" }, { id: "b" }]);
    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toHaveLength(1);
    expect(remSpy).toHaveBeenCalledTimes(0);

    await persister.persistClient({ ...JSON.parse(puts[0]), timestamp: Date.now() + 5000 });
    expect(puts).toHaveLength(1);

    remSpy.mockRestore();
    unsubscribe();
  });

  it("NLW2: an hour of tab switches on a warm profile writes at most 6 snapshots, a close still saves the newest", async () => {
    const at = Date.now();
    data.set("cache", JSON.stringify({ timestamp: at, buster: "test", clientState: { queries: [], mutations: [] } }));
    const qc = new QueryClient();
    const [unsubscribe, restored] = persistQueryClientLazily({
      queryClient: qc, persister: createIdbPersister(), buster: "test", dehydrateOptions: () => ({}),
    });
    await restored;
    const visibility = (state: DocumentVisibilityState) => {
      Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
      document.dispatchEvent(new Event("visibilitychange"));
    };
    for (let minute = 0; minute < 60; minute++) {
      qc.setQueryData(["accounts"], minute);
      visibility("hidden");
      await vi.advanceTimersByTimeAsync(60_000);
      visibility("visible");
      if (minute === 8) expect(puts).toHaveLength(0);
    }
    expect(puts.length).toBeGreaterThan(0);
    expect(puts.length).toBeLessThanOrEqual(6);
    qc.setQueryData(["accounts"], "newest");
    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(0);
    expect(puts.at(-1)).toContain("newest");
    unsubscribe();
  });
});
