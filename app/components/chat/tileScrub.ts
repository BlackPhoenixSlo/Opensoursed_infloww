import { useSyncExternalStore } from "react";

export interface ScrubState {
  liveId: number | null;
  duration: number;
  at: number;
  frame: boolean;
}

export type ScrubAction =
  | { type: "open"; id: number }
  | { type: "close"; id: number }
  | { type: "meta"; id: number; duration: number }
  | { type: "frame"; id: number }
  | { type: "seek"; id: number; at: number };

export const IDLE: ScrubState = { liveId: null, duration: 0, at: 0, frame: false };

export function scrubReducer(s: ScrubState, a: ScrubAction): ScrubState {
  if (a.type === "open") return s.liveId === a.id ? s : { ...IDLE, liveId: a.id };
  if (s.liveId !== a.id) return s;
  switch (a.type) {
    case "close":
      return IDLE;
    case "meta":
      return { ...s, duration: Number.isFinite(a.duration) && a.duration > 0 ? a.duration : 0 };
    case "frame":
      return s.frame ? s : { ...s, frame: true };
    case "seek":
      return { ...s, at: Math.max(0, s.duration > 0 ? Math.min(a.at, s.duration) : a.at) };
  }
}

export function hoverAllowed(s: ScrubState, id: number): boolean {
  return s.liveId !== id;
}

export function scrubFraction(clientX: number, left: number, width: number): number {
  if (!(width > 0)) return 0;
  return Math.min(1, Math.max(0, (clientX - left) / width));
}

let state = IDLE;
const listeners = new Set<() => void>();

export function dispatchScrub(a: ScrubAction): void {
  const next = scrubReducer(state, a);
  if (next === state) return;
  state = next;
  for (const l of listeners) l();
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export function useTileScrub(): ScrubState {
  return useSyncExternalStore(subscribe, () => state, () => IDLE);
}
