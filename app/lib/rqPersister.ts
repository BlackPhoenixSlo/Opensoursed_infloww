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
    tx.oncomplete = () => resolve(req.result);
    tx.onerror = tx.onabort = () => reject(tx.error ?? req.error);
  });
}

export function createIdbPersister(): Persister {
  return {
    async persistClient(client) {
      await run("readwrite", (s) => s.put(persistBody(client), KEY))
        .then(() => { setHasCache(true); notePersisted(); })
        .catch(() => {});
    },
    async restoreClient() {
      if (knownEmpty()) return undefined;
      const raw = await run("readonly", (s) => s.get(KEY) as IDBRequest<string | undefined>);
      if (!raw) setHasCache(false);
      return raw ? (JSON.parse(raw) as PersistedClient) : undefined;
    },
    removeClient: clearPersistedCache,
  };
}

const HIDDEN_SAVE_GAP_MS = 60_000;

let dirty = false;
let flushNow: (() => void) | null = null;

export function flushPersistedCache(): void {
  flushNow?.();
}

// Never while the page is in use: the chatter's pop-outs share one main thread, so a save on blur or on a timer freezes typing.
export function persistQueryClientLazily({
  dehydrateOptions,
  ...options
}: Omit<PersistQueryClientOptions, "dehydrateOptions"> & {
  dehydrateOptions: () => DehydrateOptions;
}): [unsubscribe: () => void, restored: Promise<void>] {
  let lastSaveAt = -Infinity;
  const save = () => {
    if (!dirty) return;
    dirty = false;
    lastSaveAt = Date.now();
    persistQueryClientSave({ ...options, dehydrateOptions: dehydrateOptions() }).catch(() => {});
  };
  const onCacheEvent = (event: { type: string }) => {
    if (event.type === "added" || event.type === "removed" || event.type === "updated") dirty = true;
  };
  const onVisibility = () => {
    if (document.visibilityState === "hidden" && Date.now() - lastSaveAt >= HIDDEN_SAVE_GAP_MS) save();
  };

  let stopped = false;
  let unsubscribe = () => { stopped = true; };
  const restored = persistQueryClientRestore(options).then(() => {
    if (stopped) return;
    const { queryClient } = options;
    const unsubQueries = queryClient.getQueryCache().subscribe(onCacheEvent);
    const unsubMutations = queryClient.getMutationCache().subscribe(onCacheEvent);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", save);
    flushNow = save;
    unsubscribe = () => {
      stopped = true;
      if (flushNow === save) flushNow = null;
      unsubQueries();
      unsubMutations();
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pagehide", save);
    };
  });
  return [() => unsubscribe(), restored];
}

export async function clearPersistedCache(): Promise<void> {
  dirty = false;
  setHasCache(false);
  if (typeof indexedDB === "undefined") return;
  try {
    await run("readwrite", (s) => s.delete(KEY));
  } catch { }
}
