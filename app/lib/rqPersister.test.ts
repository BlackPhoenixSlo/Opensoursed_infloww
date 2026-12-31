import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import type { PersistedClient } from "@tanstack/react-query-persist-client";

import { notePersisted } from "@/lib/chatterFacts";
import {
  clearPersistedCache, createIdbPersister, flushPersistedCache, HAS_CACHE_KEY, persistQueryClientLazily,
} from "@/lib/rqPersister";

vi.mock("@/lib/chatterFacts", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/chatterFacts")>();
  return { ...real, notePersisted: vi.fn(real.notePersisted) };
});

const data = new Map<string, unknown>();
const puts: unknown[] = [];
const commits: IDBTransactionMode[] = [];
let holdComplete = false;
let failPuts = 0;

function stubIndexedDB() {
  type Handler = (() => void) | null;
  const db = {
    onclose: null as Handler,
    createObjectStore: () => {},
    transaction(_store: string, mode: IDBTransactionMode) {
      const request = (run: () => unknown) => {
        const req = { result: undefined as unknown, error: null };
        queueMicrotask(() => { req.result = run(); if (!holdComplete) tx.oncomplete?.(); });
        return req;
      };
      const tx = {
        oncomplete: null as Handler,
        onerror: null as Handler,
        onabort: null as Handler,
        error: null,
        commit: () => { commits.push(mode); },
        objectStore: () => ({
          put: (v: unknown, k: string) => {
            if (failPuts === 0) return request(() => { puts.push(v); data.set(k, v); });
            failPuts -= 1;
            queueMicrotask(() => tx.onerror?.());
            return { result: undefined, error: new Error("quota") };
          },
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
beforeEach(() => { vi.mocked(notePersisted).mockClear(); data.clear(); puts.length = 0; commits.length = 0; holdComplete = false; failPuts = 0; window.localStorage.removeItem(HAS_CACHE_KEY); });

const savedKeys = () =>
  (JSON.parse(puts.at(-1) as string) as PersistedClient).clientState.queries.map((q) => q.queryKey[0]);

async function lazilyPersisted() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
  const dehydrateOptions = vi.fn(() => ({}));
  const [unsubscribe, restored] = persistQueryClientLazily({
    queryClient, persister: createIdbPersister(), buster: "test", dehydrateOptions,
  });
  await restored;
  return { queryClient, dehydrateOptions, unsubscribe };
}

const setVisibility = (state: DocumentVisibilityState) => {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  document.dispatchEvent(new Event("visibilitychange"));
};

describe("rqPersister", () => {
  it("never saves while the chatter works: a minute of cache writes and 10 blurs write nothing, pagehide saves once", async () => {
    const { queryClient, dehydrateOptions, unsubscribe } = await lazilyPersisted();
    for (let s = 0; s < 60; s++) {
      queryClient.setQueryData(["a", s % 5], s);
      if (s % 6 === 0) window.dispatchEvent(new Event("blur"));
      await vi.advanceTimersByTimeAsync(1_000);
    }
    expect(dehydrateOptions).not.toHaveBeenCalled();
    expect(puts).toEqual([]);

    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toHaveLength(1);
    expect(savedKeys()).toEqual(["a", "a", "a", "a", "a"]);
    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toHaveLength(1);
    unsubscribe();
  });

  it("hiding the tab saves at most once in 10 minutes", async () => {
    const { queryClient, unsubscribe } = await lazilyPersisted();
    queryClient.setQueryData(["a"], 1);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toHaveLength(1);

    setVisibility("visible");
    queryClient.setQueryData(["b"], 2);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toHaveLength(1);

    setVisibility("visible");
    await vi.advanceTimersByTimeAsync(600_000);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toHaveLength(2);
    expect(savedKeys()).toEqual(["a", "b"]);
    setVisibility("visible");
    unsubscribe();
  });

  it("a failed save is retried on a hide after a minute, not on every hide", async () => {
    const { queryClient, dehydrateOptions, unsubscribe } = await lazilyPersisted();
    queryClient.setQueryData(["a"], 1);
    failPuts = 1;
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(59_000);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(0);
    expect(dehydrateOptions).toHaveBeenCalledTimes(1);
    expect(puts).toEqual([]);

    await vi.advanceTimersByTimeAsync(1_000);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toHaveLength(1);
    expect(savedKeys()).toEqual(["a"]);
    setVisibility("visible");
    unsubscribe();
  });

  it("pagehide right after a failed save saves", async () => {
    const { queryClient, unsubscribe } = await lazilyPersisted();
    queryClient.setQueryData(["a"], 1);
    failPuts = 1;
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toEqual([]);
    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(0);
    expect(savedKeys()).toEqual(["a"]);
    setVisibility("visible");
    unsubscribe();
  });

  it("a save that fails after a clear leaves nothing to write and no wait", async () => {
    const { queryClient, unsubscribe } = await lazilyPersisted();
    queryClient.setQueryData(["a"], 1);
    failPuts = 1;
    window.dispatchEvent(new Event("pagehide"));
    await clearPersistedCache();
    await vi.advanceTimersByTimeAsync(0);
    expect(failPuts).toBe(0);
    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toEqual([]);

    queryClient.setQueryData(["b"], 2);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(0);
    expect(puts).toHaveLength(1);
    setVisibility("visible");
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

  it("a write after another tab cleared the cache resets the known-empty marker", async () => {
    const p = createIdbPersister();
    await p.persistClient(snapshot(5));
    window.localStorage.setItem(HAS_CACHE_KEY, "0");
    data.clear();
    const next = { ...snapshot(6), buster: "next" };
    await p.persistClient(next);
    expect(window.localStorage.getItem(HAS_CACHE_KEY)).toBeNull();
    expect(await createIdbPersister().restoreClient()).toEqual(next);
  });

  it("a known-empty marker skips the IndexedDB read; an absent one still restores", async () => {
    const p = createIdbPersister();
    data.set("cache", JSON.stringify(snapshot(4)));
    window.localStorage.setItem(HAS_CACHE_KEY, "0");
    expect(await p.restoreClient()).toBeUndefined();
    window.localStorage.removeItem(HAS_CACHE_KEY);
    expect(await p.restoreClient()).toEqual(snapshot(4));
  });

  it("pagehide on a cold profile clears known-empty synchronously and commits the readwrite tx before oncomplete fires", async () => {
    const { queryClient, unsubscribe } = await lazilyPersisted();
    expect(window.localStorage.getItem(HAS_CACHE_KEY)).toBe("0");
    expect(commits).toEqual([]);

    queryClient.setQueryData(["chatter", "self"], { chatter_id: "c1" });
    holdComplete = true;
    window.dispatchEvent(new Event("pagehide"));
    expect(window.localStorage.getItem(HAS_CACHE_KEY)).toBeNull();
    await vi.advanceTimersByTimeAsync(0);
    expect(commits).toEqual(["readwrite"]);

    holdComplete = false;
    const restored = await createIdbPersister().restoreClient();
    expect(restored?.clientState.queries.map((q) => q.queryKey)).toEqual([["chatter", "self"]]);
    unsubscribe();
  });

  it("logs the snapshot size + write ms once per write that reached IndexedDB, never for an unchanged skip", async () => {
    const p = createIdbPersister();
    await p.persistClient(snapshot(1));
    await p.persistClient(snapshot(2));
    expect(puts).toHaveLength(1);
    expect(notePersisted).toHaveBeenCalledTimes(1);

    await p.persistClient({ ...snapshot(3), buster: "next" });
    expect(puts).toHaveLength(2);
    expect(notePersisted).toHaveBeenCalledTimes(2);
  });
});
