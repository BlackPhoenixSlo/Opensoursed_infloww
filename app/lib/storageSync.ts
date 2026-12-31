import { useCallback, useSyncExternalStore } from "react";

import { registerIdentityReset } from "@/lib/identityReset";

type KeyFilter = (key: string) => boolean;
type Subscriber = { fn: (storageKey?: string | null) => void; match?: KeyFilter };

const subscribers = new Map<string, Set<Subscriber>>();
const eventListeners = new Map<string, () => void>();

function notify(set: Set<Subscriber> | undefined): void {
  if (set) for (const sub of [...set]) sub.fn();
}

function onStorage(e: StorageEvent): void {
  if (e.storageArea != null && e.storageArea !== window.localStorage) return;
  const k = e.key ?? null;
  for (const set of [...subscribers.values()]) {
    for (const sub of [...set]) {
      if (k === null || !sub.match || sub.match(k)) sub.fn(k);
    }
  }
}

function toFilter(filter?: string | KeyFilter): KeyFilter | undefined {
  if (typeof filter === "string") return (k) => k === filter;
  return filter;
}

function addSubscriber(event: string, fn: (storageKey?: string | null) => void, filter?: string | KeyFilter): () => void {
  let set = subscribers.get(event);
  if (!set) {
    set = new Set();
    if (subscribers.size === 0) window.addEventListener("storage", onStorage);
    subscribers.set(event, set);
    const listener = () => notify(subscribers.get(event));
    eventListeners.set(event, listener);
    window.addEventListener(event, listener);
  }
  const sub: Subscriber = { fn, match: toFilter(filter) };
  set.add(sub);
  return () => {
    const current = subscribers.get(event);
    if (!current?.delete(sub) || current.size > 0) return;
    subscribers.delete(event);
    const listener = eventListeners.get(event);
    eventListeners.delete(event);
    if (listener) window.removeEventListener(event, listener);
    if (subscribers.size === 0) window.removeEventListener("storage", onStorage);
  };
}

export function subscribeToStorage(event: string, filter?: string | KeyFilter): (onChange: () => void) => () => void {
  return (onChange) => addSubscriber(event, () => onChange(), filter);
}

export function readStorage(key: string | null): string | null {
  if (key === null || typeof window === "undefined") return null;
  return window.localStorage.getItem(key);
}

const pendingWrites = new Map<string, { before: string | null; next: string | null }>();

function clearPendingWrite(event: StorageEvent): void {
  if (event.storageArea !== null && event.storageArea !== window.localStorage) return;
  if (event.key === null) pendingWrites.clear();
  else {
    const pending = pendingWrites.get(event.key);
    if (pending && event.newValue !== pending.before) pendingWrites.delete(event.key);
  }
}

export function readStored(key: string | null): string | null {
  if (key === null || typeof window === "undefined") return null;
  const pending = pendingWrites.get(key);
  try {
    const raw = readStorage(key);
    return pending && pending.before === raw ? pending.next : raw;
  } catch {
    return pending?.next ?? null;
  }
}

export function writeStored(key: string, raw: string | null, event: string): void {
  let before: string | null = null;
  try {
    before = readStorage(key);
    const hadPending = pendingWrites.delete(key);
    if (before === raw) {
      if (hadPending) window.dispatchEvent(new Event(event));
      return;
    }
    if (raw === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, raw);
  } catch {
    window.addEventListener("storage", clearPendingWrite, { capture: true });
    pendingWrites.set(key, { before, next: raw });
  }
  window.dispatchEvent(new Event(event));
}

const storedCaches = new Set<() => void>();

export function registerStoredCache(drop: () => void): () => void {
  storedCaches.add(drop);
  return () => { storedCaches.delete(drop); };
}

export function dropStoredCaches(): void {
  pendingWrites.clear();
  for (const drop of storedCaches) drop();
}

registerIdentityReset(dropStoredCaches);

const KEYED_CACHE_MAX = 256;

export function createKeyedStorage(event: string): {
  read: (key: string | null) => string | null;
  write: (key: string, raw: string | null) => void;
  refresh: (key: string) => string | null;
  useRaw: (key: string | null) => string | null;
} {
  const cache = new Map<string, string | null>();
  let mounted = 0;
  const invalidate = (storageKey?: string | null) => {
    if (typeof storageKey === "string") cache.delete(storageKey);
    else cache.clear();
  };
  let dropInvalidator: (() => void) | null = null;
  let dropQueued = false;
  storedCaches.add(invalidate);

  function dropAfterRenderPass(): void {
    if (dropQueued) return;
    dropQueued = true;
    queueMicrotask(() => {
      dropQueued = false;
      if (mounted === 0) cache.clear();
    });
  }

  function snapshot(key: string | null): string | null {
    if (key === null || typeof window === "undefined") return null;
    if (cache.has(key)) return cache.get(key) ?? null;
    const raw = readStored(key);
    if (cache.size >= KEYED_CACHE_MAX) cache.clear();
    cache.set(key, raw);
    if (mounted === 0) dropAfterRenderPass();
    return raw;
  }

  function read(key: string | null): string | null {
    if (key === null || typeof window === "undefined") return null;
    return mounted > 0 ? snapshot(key) : readStored(key);
  }

  function write(key: string, raw: string | null): void {
    cache.delete(key);
    writeStored(key, raw, event);
  }

  function refresh(key: string): string | null {
    const raw = readStored(key);
    if (cache.has(key) && cache.get(key) !== raw) {
      cache.delete(key);
      if (typeof window !== "undefined") window.dispatchEvent(new Event(event));
    }
    return raw;
  }

  function subscribeKey(key: string | null, onChange: () => void): () => void {
    if (mounted++ === 0) {
      cache.clear();
      dropInvalidator = addSubscriber(event, invalidate, (k) => cache.has(k));
    }
    const filter: KeyFilter = key === null ? () => false : (k) => k === key;
    const off = addSubscriber(event, () => onChange(), filter);
    return () => {
      off();
      if (--mounted > 0) return;
      dropInvalidator?.();
      dropInvalidator = null;
      cache.clear();
    };
  }

  const server = () => null;

  function useRaw(key: string | null): string | null {
    const sub = useCallback((onChange: () => void) => subscribeKey(key, onChange), [key]);
    return useSyncExternalStore(sub, () => snapshot(key), server);
  }

  return { read, write, refresh, useRaw };
}

export function createStoredValue<T>(
  key: string,
  event: string,
  def: T,
  decode: (raw: string | null) => T,
  encode: (v: T) => string | null,
): {
  read: () => T;
  set: (next: T) => void;
  update: (fn: (cur: T) => T) => void;
  use: () => [T, (next: T) => void];
} {
  let cache: { v: T } | null = null;
  let mounted = 0;
  const invalidate = () => { cache = null; };
  let dropInvalidator: (() => void) | null = null;
  let dropQueued = false;
  storedCaches.add(invalidate);

  function dropAfterRenderPass(): void {
    if (dropQueued) return;
    dropQueued = true;
    queueMicrotask(() => {
      dropQueued = false;
      if (mounted === 0) cache = null;
    });
  }

  function load(): T {
    return decode(readStored(key));
  }

  function snapshot(): T {
    if (typeof window === "undefined") return def;
    if (cache) return cache.v;
    const v = load();
    cache = { v };
    if (mounted === 0) dropAfterRenderPass();
    return v;
  }

  function read(): T {
    if (typeof window === "undefined") return def;
    return mounted > 0 ? snapshot() : load();
  }

  function set(next: T): void {
    cache = null;
    writeStored(key, encode(next), event);
  }

  const update = (fn: (cur: T) => T): void => set(fn(load()));

  function subscribe(onChange: () => void): () => void {
    if (mounted++ === 0) {
      cache = null;
      dropInvalidator = addSubscriber(event, invalidate, key);
    }
    const off = addSubscriber(event, () => onChange(), key);
    return () => {
      off();
      if (--mounted > 0) return;
      dropInvalidator?.();
      dropInvalidator = null;
      cache = null;
    };
  }

  const server = () => def;

  function useStoredValue(): [T, (next: T) => void] {
    return [useSyncExternalStore(subscribe, snapshot, server), set];
  }

  return { read, set, update, use: useStoredValue };
}

export function createStoredFlag(key: string, event: string, def: boolean) {
  const stored = def ? "0" : "1";
  return createStoredValue<boolean>(
    key,
    event,
    def,
    (raw) => (raw === stored ? !def : def),
    (v) => (v === def ? null : stored),
  );
}
