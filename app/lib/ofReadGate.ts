import { APP_OPEN_WARM_FALLBACK_MS, type TabLease } from "@/lib/viewLease";

export type ReadGate = "off" | "once" | "live";

export const REFRESH_OLDER_MS = 30_000;
export const FALLBACK_QUIET_MS = 20_000;
export const FALLBACK_MAX_MS = 300_000;

export function fallbackDeadline(loadedAt: number, lastArmAt: number): number {
  return Math.min(loadedAt + FALLBACK_MAX_MS,
    Math.max(loadedAt + APP_OPEN_WARM_FALLBACK_MS, lastArmAt + FALLBACK_QUIET_MS));
}

// Unleased Creators have no interval or focus refetch: off until armed, then once (refetch only when invalidated).
export function readGate(o: { leased: boolean; armed: boolean }): ReadGate {
  return o.leased ? "live" : o.armed ? "once" : "off";
}

export function onScreenGate(gate: ReadGate): ReadGate {
  return gate === "off" ? "once" : gate;
}

export function gateOptions(gate: ReadGate): {
  enabled?: false; staleTime?: number; refetchInterval?: false; refetchOnWindowFocus?: false;
} {
  if (gate === "off") return { enabled: false };
  // eslint-disable-next-line local/no-fixed-polling -- `false` turns the reader's own poll off, it adds none
  if (gate === "once") return { staleTime: Infinity, refetchInterval: false, refetchOnWindowFocus: false };
  return {};
}

export function gainedOf(prev: TabLease, next: TabLease): string[] {
  const out = [...next.leased].filter((a) => !prev.leased.has(a));
  if (next.selected && next.selected !== prev.selected && !out.includes(next.selected)) out.push(next.selected);
  return out;
}

export function wantsRefresh(dataUpdatedAt: number, now: number): boolean {
  return now - dataUpdatedAt > REFRESH_OLDER_MS;
}


const armed = new Set<string>();
let fallbackDue = false;
let fallbackTimer: ReturnType<typeof setTimeout> | null = null;
let pendingVisListener: (() => void) | null = null;
let lastArmAt = 0;
let loadedAt = typeof performance !== "undefined" && performance.timeOrigin ? Math.floor(performance.timeOrigin) : Date.now();
const listeners = new Set<() => void>();

function clearPendingVis(): void {
  if (!pendingVisListener) return;
  if (typeof document !== "undefined") document.removeEventListener("visibilitychange", pendingVisListener);
  pendingVisListener = null;
}

function bump(): void {
  for (const fn of listeners) fn();
}

export function armRead(accountId: string | undefined | null): void {
  if (!accountId || armed.has(accountId)) return;
  armed.add(accountId);
  lastArmAt = Date.now();
  bump();
}

export function isArmed(accountId: string): boolean {
  return fallbackDue || armed.has(accountId);
}

export function onArmed(fn: () => void): () => void {
  listeners.add(fn);
  if (!fallbackDue && fallbackTimer === null && pendingVisListener === null) startFallbackTimer();
  return () => { listeners.delete(fn); };
}

function fireFallback(): void {
  fallbackDue = true;
  bump();
}

function startFallbackTimer(): void {
  const deadline = Math.ceil(fallbackDeadline(loadedAt, lastArmAt));
  const wait = Math.min(FALLBACK_MAX_MS, Math.max(0, deadline - Date.now()));
  fallbackTimer = setTimeout(() => {
    fallbackTimer = null;
    if (Date.now() < Math.ceil(fallbackDeadline(loadedAt, lastArmAt))) return startFallbackTimer();
    if (typeof document !== "undefined" && document.visibilityState === "hidden") {
      clearPendingVis();
      pendingVisListener = () => {
        if (document.visibilityState === "hidden") return;
        clearPendingVis();
        fireFallback();
      };
      document.addEventListener("visibilitychange", pendingVisListener);
      return;
    }
    fireFallback();
  }, wait);
}

export function resetReadGate(at: number = Date.now()): void {
  armed.clear();
  fallbackDue = false;
  if (fallbackTimer !== null) clearTimeout(fallbackTimer);
  fallbackTimer = null;
  clearPendingVis();
  lastArmAt = 0;
  loadedAt = at;
}
