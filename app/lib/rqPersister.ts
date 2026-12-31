import type { DehydrateOptions } from "@tanstack/react-query";
import {
  persistQueryClientRestore,
  persistQueryClientSave,
  type PersistQueryClientOptions,
  type PersistedClient,
  type Persister,
} from "@tanstack/react-query-persist-client";
import { notePersisted, persistBody } from "@/lib/chatterFacts";

const DB_NAME = "chatterly-rq";
const STORE = "snapshot";
const KEY = "cache";
export const LEGACY_LOCALSTORAGE_KEY = "chatterly-rq-cache";
export const HAS_CACHE_KEY = "chatterly-rq-has-cache";

let clearGen = 0;
let lastSaveAt = -Infinity;

const stripTimestamp = (body: string) => body.replace(/"timestamp":\d+,?/, "");

function knownEmpty(): boolean {
  try {
    return window.localStorage.getItem(HAS_CACHE_KEY) === "0";
  } catch {
    return false;
  }
}

function setHasCache(present: boolean): void {
  if (typeof window === "undefined") return;
  try {
    if (present) window.localStorage.removeItem(HAS_CACHE_KEY);
    else window.localStorage.setItem(HAS_CACHE_KEY, "0");
  } catch { }
}

let dbPromise: Promise<IDBDatabase> | null = null;
function openDb(): Promise<IDBDatabase> {
  dbPromise ??= new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => {
            // Safari may close an idle connection: reopen next time
      req.result.onclose = () => { dbPromise = null; };
      resolve(req.result);
    };
    req.onerror = () => { dbPromise = null; reject(req.error); };
  });
  return dbPromise;
}

async function run<T>(mode: IDBTransactionMode, op: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, mode);
    const req = op(tx.objectStore(STORE));
    if (mode === "readwrite") tx.commit?.();
    tx.oncomplete = () => resolve(req.result);
    tx.onerror = tx.onabort = () => reject(tx.error ?? req.error);
  });
}

export function createIdbPersister(): Persister {
  let seenGen = clearGen;
  let lastSavedKey: string | null = null;

  const syncGen = () => {
    if (seenGen === clearGen) return;
    seenGen = clearGen;
    lastSavedKey = null;
  };

  return {
    async persistClient(client) {
      syncGen();
      const gen = clearGen;
      let body: string;
      try { body = persistBody(client); } catch { return; }
      const key = stripTimestamp(body);
      if (lastSavedKey === key) return;
      if (knownEmpty()) setHasCache(true);
      try {
        await run("readwrite", (s) => s.put(body, KEY));
        lastSavedKey = key;
        notePersisted();
      } catch {
        if (gen !== clearGen) return;
        dirty = true;
        lastSaveAt = Date.now() - HIDDEN_SAVE_GAP_MS + FAILED_SAVE_GAP_MS;
      }
    },
    async restoreClient() {
      syncGen();
      if (knownEmpty()) return undefined;
      const raw = await run("readonly", (s) => s.get(KEY) as IDBRequest<string | undefined>);
      if (!raw) {
        setHasCache(false);
        lastSavedKey = null;
        return undefined;
      }
      lastSavedKey = stripTimestamp(raw);
      const client = JSON.parse(raw) as PersistedClient;
      lastSaveAt = Math.min(client.timestamp, Date.now());
      return client;
    },
    removeClient: clearPersistedCache,
  };
}

const HIDDEN_SAVE_GAP_MS = 600_000;
const FAILED_SAVE_GAP_MS = 60_000;

let dirty = false;
let flushNow: (() => void) | null = null;

export function flushPersistedCache(): void {
  flushNow?.();
}

// Never while the page is in use: the chatter's pop-outs share one main thread, so a save on blur or on a timer freezes typing.
export function persistQueryClientLazily({
  dehydrateOptions,
  shouldPersistQueryKey,
  ...options
}: Omit<PersistQueryClientOptions, "dehydrateOptions"> & {
  dehydrateOptions: () => DehydrateOptions;
  shouldPersistQueryKey?: (queryKey: readonly unknown[]) => boolean;
}): [unsubscribe: () => void, restored: Promise<void>] {
  lastSaveAt = -Infinity;
  const save = () => {
    if (!dirty) return;
    dirty = false;
    lastSaveAt = Date.now();
    persistQueryClientSave({ ...options, dehydrateOptions: dehydrateOptions() }).catch(() => {});
  };
  const onQueryEvent = (event: { type: string; query: { queryKey: readonly unknown[] } }) => {
    if (event.type !== "added" && event.type !== "removed" && event.type !== "updated") return;
    if (shouldPersistQueryKey && !shouldPersistQueryKey(event.query.queryKey)) return;
    dirty = true;
  };
  const onVisibility = () => {
    if (document.visibilityState === "hidden" && Date.now() - lastSaveAt >= HIDDEN_SAVE_GAP_MS) save();
  };

  let stopped = false;
  let unsubscribe = () => { stopped = true; };
  const restored = persistQueryClientRestore(options).then(() => {
    if (stopped) return;
    const { queryClient } = options;
    const unsubQueries = queryClient.getQueryCache().subscribe(onQueryEvent);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", save);
    flushNow = save;
    unsubscribe = () => {
      stopped = true;
      if (flushNow === save) flushNow = null;
      unsubQueries();
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pagehide", save);
    };
  });
  return [() => unsubscribe(), restored];
}

export async function clearPersistedCache(): Promise<void> {
  dirty = false;
  lastSaveAt = -Infinity;
  clearGen += 1;
  setHasCache(false);
  if (typeof indexedDB === "undefined") return;
  try {
    await run("readwrite", (s) => s.delete(KEY));
  } catch { }
}
