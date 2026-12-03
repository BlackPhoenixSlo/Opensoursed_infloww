import { useSyncExternalStore } from "react";

export const PING_EVERY_MS = 5_000;
export const PING_PATH = "/livez";

export type UpdatingState =
  | { phase: "ok" }
  | { phase: "suspect" }
  | { phase: "updating" };

export type UpdatingAction =
  | { type: "fail" }
  | { type: "pingFailed" }
  | { type: "ok" };

export const UPDATING_OK: UpdatingState = { phase: "ok" };
const UPDATING: UpdatingState = { phase: "updating" };

export function updatingReducer(s: UpdatingState, a: UpdatingAction): UpdatingState {
  switch (a.type) {
    case "ok":
      return s.phase === "ok" ? s : UPDATING_OK;
    case "pingFailed":
      return s.phase === "suspect" ? UPDATING : s;
    case "fail":
      return s.phase === "ok" ? { phase: "suspect" } : s;
  }
}

let state: UpdatingState = UPDATING_OK;
let pinging = false;
let timer: ReturnType<typeof setTimeout> | null = null;
const listeners = new Set<() => void>();

function dispatch(a: UpdatingAction): void {
  const next = updatingReducer(state, a);
  if (next === state) return;
  state = next;
  if (state.phase === "ok" && timer != null) { clearTimeout(timer); timer = null; }
  listeners.forEach((l) => l());
}

function step(): void {
  if (state.phase === "ok" || pinging || timer != null) return;
  if (state.phase === "suspect") { void ping(); return; }
  timer = setTimeout(() => { timer = null; void ping(); }, PING_EVERY_MS);
}

async function ping(): Promise<void> {
  pinging = true;
  let ok = false;
  try {
    const r = await fetch(PING_PATH, { cache: "no-store", credentials: "same-origin", signal: AbortSignal.timeout(4_000) });
    ok = r.ok;
  } catch { }
  pinging = false;
  dispatch(ok ? { type: "ok" } : { type: "pingFailed" });
  step();
}

export function relayUnreachable(): void {
  if (typeof window === "undefined" || navigator.onLine === false) return;
  dispatch({ type: "fail" });
  step();
}

export function relayAnswered(): void {
  dispatch({ type: "ok" });
}

export function relayUpdating(): boolean {
  return state.phase === "updating";
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export function useRelayUpdating(): boolean {
  return useSyncExternalStore(subscribe, relayUpdating, () => false);
}

export function resetRelayUpdating(): void {
  if (timer != null) clearTimeout(timer);
  timer = null;
  pinging = false;
  state = UPDATING_OK;
  listeners.forEach((l) => l());
}
