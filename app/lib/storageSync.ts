import { useSyncExternalStore } from "react";

export function subscribeToStorage(event: string): (onChange: () => void) => () => void {
  return (onChange) => {
    window.addEventListener(event, onChange);
    window.addEventListener("storage", onChange);
    return () => {
      window.removeEventListener(event, onChange);
      window.removeEventListener("storage", onChange);
    };
  };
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

export function createStoredValue<T>(
  key: string,
  event: string,
  def: T,
  decode: (raw: string | null) => T,
  encode: (v: T) => string | null,
): {
  read: () => T;
  use: () => [T, (next: T) => void];
} {
  function read(): T {
    return typeof window === "undefined" ? def : decode(readStored(key));
  }

  function set(next: T): void {
    writeStored(key, encode(next), event);
  }

  const subscribe = subscribeToStorage(event);
  const server = () => def;

  function useStoredValue(): [T, (next: T) => void] {
    return [useSyncExternalStore(subscribe, read, server), set];
  }

  return { read, use: useStoredValue };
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
