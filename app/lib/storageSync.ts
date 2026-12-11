import { useSyncExternalStore } from "react";

const subscribers = new Map<string, Set<() => void>>();
const eventListeners = new Map<string, () => void>();

function notify(set: Set<() => void> | undefined): void {
  if (set) for (const fn of [...set]) fn();
}

function onStorage(): void {
  for (const set of [...subscribers.values()]) notify(set);
}

function addSubscriber(event: string, fn: () => void): () => void {
  let set = subscribers.get(event);
  if (!set) {
    set = new Set();
    if (subscribers.size === 0) window.addEventListener("storage", onStorage);
    subscribers.set(event, set);
    const listener = () => notify(subscribers.get(event));
    eventListeners.set(event, listener);
    window.addEventListener(event, listener);
  }
  set.add(fn);
  return () => {
    const current = subscribers.get(event);
    if (!current?.delete(fn) || current.size > 0) return;
    subscribers.delete(event);
    const listener = eventListeners.get(event);
    eventListeners.delete(event);
    if (listener) window.removeEventListener(event, listener);
    if (subscribers.size === 0) window.removeEventListener("storage", onStorage);
  };
}

export function subscribeToStorage(event: string): (onChange: () => void) => () => void {
  return (onChange) => addSubscriber(event, () => onChange());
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
    if (raw === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, raw);
    pendingWrites.delete(key);
  } catch {
    window.addEventListener("storage", clearPendingWrite, { capture: true });
    pendingWrites.set(key, { before, next: raw });
  }
  window.dispatchEvent(new Event(event));
}

const storedCaches = new Set<() => void>();

export function dropStoredCaches(): void {
  for (const drop of storedCaches) drop();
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

  function subscribe(onChange: () => void): () => void {
    if (mounted++ === 0) {
      cache = null;
      dropInvalidator = addSubscriber(event, invalidate);
    }
    const off = addSubscriber(event, () => onChange());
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

  return { read, set, use: useStoredValue };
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
