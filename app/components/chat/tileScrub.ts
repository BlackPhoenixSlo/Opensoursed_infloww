import { useCallback, useId, useSyncExternalStore } from "react";

export interface ScrubState {
  duration: number;
  at: number;
  frame: boolean;
}

export type ScrubAction =
  | { type: "meta"; duration: number }
  | { type: "frame" }
  | { type: "seek"; at: number };

export const IDLE: ScrubState = { duration: 0, at: 0, frame: false };

export function scrubReducer(s: ScrubState, a: ScrubAction): ScrubState {
  switch (a.type) {
    case "meta":
      return { ...s, duration: Number.isFinite(a.duration) && a.duration > 0 ? a.duration : 0 };
    case "frame":
      return s.frame ? s : { ...s, frame: true };
    case "seek":
      return { ...s, at: Math.max(0, s.duration > 0 ? Math.min(a.at, s.duration) : a.at) };
  }
}

export function scrubFraction(clientX: number, left: number, width: number): number {
  if (!(width > 0)) return 0;
  return Math.min(1, Math.max(0, (clientX - left) / width));
}

let owner: string | null = null;
const listeners = new Map<string, () => void>();

function setOwner(next: string | null): void {
  if (next === owner) return;
  const prev = owner;
  owner = next;
  if (prev !== null) listeners.get(prev)?.();
  if (next !== null) listeners.get(next)?.();
}

export function useScrubOwner() {
  const id = useId();
  const subscribe = useCallback((listener: () => void) => {
    listeners.set(id, listener);
    return () => {
      if (listeners.get(id) === listener) listeners.delete(id);
    };
  }, [id]);
  return {
    live: useSyncExternalStore(subscribe, () => owner === id, () => false),
    open: useCallback(() => setOwner(id), [id]),
    close: useCallback(() => { if (owner === id) setOwner(null); }, [id]),
  };
}
