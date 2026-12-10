import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import type { PersistedClient } from "@tanstack/react-query-persist-client";

import {
  clearPersistedCache, createIdbPersister, flushPersistedCache, HAS_CACHE_KEY, persistQueryClientLazily,
} from "@/lib/rqPersister";

const data = new Map<string, unknown>();
const puts: unknown[] = [];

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
          put: (v: unknown, k: string) => request(() => { puts.push(v); data.set(k, v); }),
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

const snapshot = (n: number): PersistedClient => ({
  timestamp: n,
  buster: "test",
  clientState: { queries: [], mutations: [] },
});

beforeAll(() => { stubIndexedDB(); vi.useFakeTimers(); });
afterAll(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
beforeEach(() => { data.clear(); puts.length = 0; window.localStorage.removeItem(HAS_CACHE_KEY); });

const savedKeys = () =>
  (JSON.parse(puts.at(-1) as string) as PersistedClient).clientState.queries.map((q) => q.queryKey[0]);

async function lazilyPersisted(throttleMs = 4_000) {
  const queryClient = new QueryClient();
  const dehydrateOptions = vi.fn(() => ({}));
  const [unsubscribe, restored] = persistQueryClientLazily({
    queryClient, persister: createIdbPersister(), buster: "test", throttleMs, dehydrateOptions,
  });
  await restored;
  return { queryClient, dehydrateOptions, unsubscribe };
}

describe("rqPersister", () => {
  it("saves once per throttle window, the cache as it stands then", async () => {
    const { queryClient, dehydrateOptions, unsubscribe } = await lazilyPersisted();
    queryClient.setQueryData(["a"], 1);
    queryClient.setQueryData(["b"], 2);
    queryClient.setQueryData(["a"], 3);
    await vi.advanceTimersByTimeAsync(3_999);
    expect(puts).toEqual([]);

    await vi.advanceTimersByTimeAsync(1_001);
    expect(dehydrateOptions).toHaveBeenCalledTimes(1);
    expect(puts).toHaveLength(1);
    expect(savedKeys()).toEqual(["a", "b"]);
    unsubscribe();
  });

  it("a blur (a pop-out opening) saves at once", async () => {
    const { queryClient, unsubscribe } = await lazilyPersisted();
    queryClient.setQueryData(["a"], 1);
    window.dispatchEvent(new Event("blur"));
    await vi.advanceTimersByTimeAsync(0);
    expect(savedKeys()).toEqual(["a"]);

    await vi.advanceTimersByTimeAsync(10_000);
    expect(puts).toHaveLength(1);
    unsubscribe();
  });

  it("flushPersistedCache saves at once (a write the next page load must see), and is a no-op once unsubscribed", async () => {
    const { queryClient, unsubscribe } = await lazilyPersisted();
    queryClient.setQueryData(["a"], 1);
    flushPersistedCache();
    await vi.advanceTimersByTimeAsync(0);
    expect(savedKeys()).toEqual(["a"]);

    unsubscribe();
    queryClient.setQueryData(["b"], 2);
    flushPersistedCache();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(puts).toHaveLength(1);
  });

  it("a clear cancels the save still waiting, and a later flush has nothing to write", async () => {
    const { queryClient, unsubscribe } = await lazilyPersisted();
    queryClient.setQueryData(["a"], 1);
    await clearPersistedCache();
    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(10_000);

    expect(puts).toEqual([]);
    expect(await createIdbPersister().restoreClient()).toBeUndefined();
    unsubscribe();
  });

  it("restores the snapshot it wrote, and nothing once removed", async () => {
    const p = createIdbPersister();
    const marker = () => window.localStorage.getItem(HAS_CACHE_KEY);
    expect(await p.restoreClient()).toBeUndefined();
    expect(marker()).toBe("0");
    await p.persistClient(snapshot(3));
    expect(marker()).toBeNull();

    expect(await p.restoreClient()).toEqual(snapshot(3));
    await p.removeClient();
    expect(marker()).toBe("0");
    expect(await p.restoreClient()).toBeUndefined();
  });

  it("a known-empty marker skips the IndexedDB read; an absent one still restores", async () => {
    const p = createIdbPersister();
    data.set("cache", JSON.stringify(snapshot(4)));
    window.localStorage.setItem(HAS_CACHE_KEY, "0");
    expect(await p.restoreClient()).toBeUndefined();
    window.localStorage.removeItem(HAS_CACHE_KEY);
    expect(await p.restoreClient()).toEqual(snapshot(4));
  });
});
