export const ACTOR_RENEW_MS = 5 * 60 * 1000;

export type RenewOutcome = "ok" | "retry" | "denied";

let inflight: Promise<RenewOutcome> | null = null;
let timer: ReturnType<typeof setInterval> | null = null;
let first: Promise<boolean> | null = null;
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
    .then((r): RenewOutcome => r.ok ? "ok" : r.status === 401 || r.status === 403 ? "denied" : "retry", () => "retry" as const)
    .then((o) => { if (o === "ok") for (const fn of renewed) heard(fn); return o; })
    .finally(() => { inflight = null; });
  return inflight;
}

function heard(fn: () => void): void {
  try { fn(); } catch (err) { console.error("[actor] renew listener error", err); }
}

// Cells accept a cached oi_actor for 15 min, so a reload while Control restarts must not wait on the mint; after sign-in (no oi_actor) the Cell's actor_ 401 waits for the first mint instead.
function keepFresh(): Promise<boolean> | null {
  if (typeof window === "undefined") return null;
  if (timer == null) {
    timer = setInterval(() => { void renewActor(); }, ACTOR_RENEW_MS);
    const mint = renewActor();
    first = mint;
    void mint.finally(() => { if (first === mint) first = null; });
  }
  return first;
}

export function resetActorRenewal(): void {
  if (timer != null) clearInterval(timer);
  timer = null;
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
