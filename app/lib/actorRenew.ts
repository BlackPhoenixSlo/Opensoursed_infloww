export const ACTOR_RENEW_MS = 60 * 60 * 1000;
export const RETRY_MS = 60_000;
export const RETRY_CAP_MS = 15 * 60_000;
export const SPREAD = 0.15;
export const WAKE_SPREAD_MS = 5_000;

export function spread(ms: number, rand: number): number {
  return Math.round(ms * (1 - SPREAD + 2 * SPREAD * rand));
}

export function renewGap(lifeMs: number, rand: number): number {
  return spread(Math.min(ACTOR_RENEW_MS, Math.max(RETRY_MS, (lifeMs * 2) / 3)), rand);
}

export function retryGap(failures: number, rand: number): number {
  return spread(Math.min(RETRY_MS * 2 ** Math.max(0, failures - 1), RETRY_CAP_MS), rand);
}

export function wakeDelay(rand: number): number {
  return Math.round(rand * WAKE_SPREAD_MS);
}

export type RenewOutcome = "ok" | "retry" | "denied";

let inflight: Promise<RenewOutcome> | null = null;
let started = false;
let first: Promise<boolean> | null = null;
let dueAt = 0;
let soon: ReturnType<typeof setTimeout> | null = null;
let unwake: (() => void) | null = null;
let failures = 0;
let waking: ReturnType<typeof setTimeout> | null = null;
const renewed = new Set<() => void>();

export function onActorRenewed(fn: () => void): () => void {
  renewed.add(fn);
  return () => { renewed.delete(fn); };
}

export function renewActor(): Promise<boolean> {
  return renewActorOutcome().then((o) => o === "ok");
}

export function renewActorOutcome(): Promise<RenewOutcome> {
  inflight ??= fetch("/auth/actor", {
    method: "POST",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal: AbortSignal.timeout(10_000),
  })
    .then((r): RenewOutcome => {
      if (!r.ok) {
        if (r.status !== 401 && r.status !== 403) return "retry";
        void import("./authSnapshot").then((m) => m.broadcastAuthChange("actor-denied"));
        return "denied";
      }
      due(undefined);
      void r.json().then((b) => { if (typeof b?.exp === "number") due(b.exp); }, () => {});
      for (const fn of renewed) heard(fn);
      return "ok";
    }, () => "retry" as const)
    .finally(() => { inflight = null; });
  return inflight;
}

function due(exp: unknown): void {
  const life = typeof exp === "number" ? exp * 1000 - Date.now() : Infinity;
  const gap = renewGap(life, Math.random());
  dueAt = Date.now() + gap;
  arm(gap);
}

function arm(gap: number): void {
  if (soon != null) clearTimeout(soon);
  soon = started ? setTimeout(() => { soon = null; void scheduled(); }, gap) : null;
}

function scheduled(): Promise<boolean> {
  return renewActorOutcome().then((o) => {
    failures = o === "retry" ? failures + 1 : 0;
    if (o !== "ok") arm(o === "denied" ? spread(ACTOR_RENEW_MS, Math.random()) : retryGap(failures, Math.random()));
    return o === "ok";
  });
}

function heard(fn: () => void): void {
  try { fn(); } catch (err) { console.error("[actor] renew listener error", err); }
}

// Cells accept a cached oi_actor for a day, so a reload while Control restarts must not wait on the mint; after sign-in (no oi_actor) the Cell's actor_ 401 waits for the first mint instead.
function keepFresh(): Promise<boolean> | null {
  if (typeof window === "undefined") return null;
  if (!started) {
    started = true;
    unwake = watchWake();
    const mint = scheduled();
    first = mint;
    void mint.finally(() => { if (first === mint) first = null; });
  }
  return first;
}

function watchWake(): () => void {
  if (typeof window.addEventListener !== "function" || typeof document === "undefined") return () => {};
  const wake = () => {
    if (Date.now() < dueAt || waking != null) return;
    waking = setTimeout(() => { waking = null; if (Date.now() >= dueAt) void scheduled(); }, wakeDelay(Math.random()));
  };
  const shown = () => { if (document.visibilityState === "visible") wake(); };
  window.addEventListener("online", wake);
  document.addEventListener("visibilitychange", shown);
  return () => { window.removeEventListener("online", wake); document.removeEventListener("visibilitychange", shown); };
}

export function resetActorRenewal(): void {
  started = false;
  unwake?.();
  unwake = null;
  if (soon != null) clearTimeout(soon);
  soon = null;
  if (waking != null) clearTimeout(waking);
  waking = null;
  failures = 0;
  dueAt = 0;
  inflight = null;
  first = null;
}

export async function fetchRenewing(
  url: string, init: RequestInit, onWait?: (renewal: Promise<boolean>) => () => void,
): Promise<Response> {
  const minting = keepFresh();
  const r = await fetch(url, init);
  if (r.status !== 401 || url.startsWith("/auth/")) return r;
  const body = await r.clone().json().catch(() => null);
  const error = body?.detail?.error;
  if (typeof error !== "string" || !error.startsWith("actor_")) return r;
  const renewal = minting ?? renewActor();
  const done = onWait?.(renewal);
  try {
    if (!(await beforeAbort(renewal, init.signal))) return r;
  } finally {
    done?.();
  }
  return fetch(url, init);
}

function beforeAbort(renewed: Promise<boolean>, signal: AbortSignal | null | undefined): Promise<boolean> {
  if (!signal) return renewed;
  if (signal.aborted) return Promise.resolve(false);
  return new Promise((resolve) => {
    const stop = () => resolve(false);
    signal.addEventListener("abort", stop, { once: true });
    void renewed.then((ok) => { signal.removeEventListener("abort", stop); resolve(ok && !signal.aborted); });
  });
}
