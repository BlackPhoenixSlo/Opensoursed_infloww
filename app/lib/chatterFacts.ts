import { onUserInput } from "./idle";
import { lazyModule } from "./lazyModule";

export type ChatterFactsMeta = Record<string, unknown>;
export type ChatterFactsDeps = {
  perfLog: (opId: string, kind: string, phase: "done", meta?: ChatterFactsMeta) => void;
  perfOpId: (scope: string) => string;
  perfBeforeUnload: (fn: () => void) => unknown;
};
export interface ProbeHooks {
  bench: () => number | undefined;
  gpuRenderer: () => string | undefined;
  idbRtt: () => Promise<number | undefined>;
}
export interface ChatterProbeRuntime extends ProbeHooks {
  stats: () => ChatterFactsMeta;
}

type Script = {
  duration: number;
  sourceURL?: string;
  sourceFunctionName?: string;
  invoker?: string;
  invokerType?: string;
  forcedStyleAndLayoutDuration?: number;
};

const SSE_EVERY_MS = 3_600_000;
const PERSIST_EVERY_MS = 300_000;
const PERSIST_SLOW_MS = 50;
const SSE_EPISODE_MS = 10_000;
const OTHER_SCRIPT = "external.js";
const ANON_SCRIPT = "anonymous.js";
const INLINE_SCRIPT = "inline.js";
const MB = 1_048_576;

const round1 = (n: number) => Math.round(n * 10) / 10;
const num = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const pos = (v: unknown): v is number => num(v) && v > 0;

export function defined(meta: ChatterFactsMeta): ChatterFactsMeta {
  return Object.fromEntries(Object.entries(meta).filter(([, v]) => v !== undefined));
}

export function heap(): { heapUsedMb?: number; heapLimitMb?: number } {
  try {
    const m = typeof performance === "undefined" ? undefined
      : (performance as Performance & { memory?: { usedJSHeapSize?: number; jsHeapSizeLimit?: number } }).memory;
    return {
      ...(num(m?.usedJSHeapSize) ? { heapUsedMb: round1(m.usedJSHeapSize / MB) } : {}),
      ...(num(m?.jsHeapSizeLimit) ? { heapLimitMb: round1(m.jsHeapSizeLimit / MB) } : {}),
    };
  } catch {
    return {};
  }
}

function sameOrigin(url: unknown): URL | undefined {
  if (typeof url !== "string" || !url || typeof location === "undefined") return undefined;
  try {
    const u = new URL(url, location.href);
    return u.origin === location.origin && /^https?:$/.test(u.protocol) ? u : undefined;
  } catch {
    return undefined;
  }
}

const INVOKERS = new Set(["user-callback", "event-listener", "resolve-promise", "reject-promise", "classic-script", "module-script"]);
const FN_IDENT = /^[A-Za-z_$][A-Za-z0-9_$]{0,63}$/;
const SAFE_EVENTS = new Set([
  "click", "pointerdown", "pointerup", "mousedown", "mouseup", "keydown", "keyup", "input", "change",
  "scroll", "wheel", "focus", "blur", "load", "error", "message", "visibilitychange", "popstate",
  "touchstart", "touchend", "resize", "storage", "open",
]);

function normalizeFnName(raw: unknown): string | undefined {
  if (typeof raw !== "string" || !raw) return undefined;
  const cleaned = raw.replace(/^(?:bound|async)\s+/, "").trim();
  if (FN_IDENT.test(cleaned)) return cleaned;
  const dot = cleaned.lastIndexOf(".");
  if (dot >= 0) {
    const tail = cleaned.slice(dot + 1);
    if (FN_IDENT.test(tail)) return tail;
  }
  return undefined;
}

export function invokerToken(raw: unknown): string | undefined {
  if (typeof raw !== "string" || !raw) return undefined;
  if (raw === "TimerHandler:setTimeout") return "inv_setTimeout";
  if (raw === "TimerHandler:setInterval") return "inv_setInterval";
  if (raw === "FrameRequestCallback") return "inv_rAF";
  if (raw === "IdleRequestCallback") return "inv_rIC";
  if (raw.startsWith("ResizeObserver")) return "inv_ResizeObserver";
  if (raw.startsWith("IntersectionObserver")) return "inv_IntersectionObserver";
  if (raw.startsWith("Mutation")) return "inv_MutationObserver";
  if (raw.startsWith("MessagePort.")) return "inv_MessagePort";
  if (raw.startsWith("EventSource.")) return "inv_EventSource";
  if (raw.startsWith("IDBRequest.") || raw.startsWith("IDBTransaction.")) return "inv_IDB";
  if (raw.startsWith("Promise.")) return "inv_Promise";
  const ev = /\.on([a-z]+)$/.exec(raw);
  if (ev && SAFE_EVENTS.has(ev[1])) {
    if (raw.startsWith("Window.")) return `inv_Window_${ev[1]}`;
    return `inv_on_${ev[1]}`;
  }
  return undefined;
}

export function scriptFile(url: unknown): string | undefined {
  if (typeof url !== "string" || !url) return undefined;
  const base = url.split(/[?#]/, 1)[0].split("/").pop() ?? "";
  return /^[A-Za-z0-9_.$-]{1,64}$/.test(base) && /\.(?:js|mjs|cjs)$/.test(base) ? base : undefined;
}

export function topScripts(
  entry: PerformanceEntry & {
    scripts?: readonly Script[];
    renderStart?: number;
    styleAndLayoutStart?: number;
    firstUIEventTimestamp?: number;
  },
): ChatterFactsMeta {
  const out: ChatterFactsMeta = {};
  const end = num(entry.startTime) && num(entry.duration) ? entry.startTime + entry.duration : undefined;
  if (end !== undefined && pos(entry.renderStart) && end > entry.renderStart) {
    out.renderMs = round1(end - entry.renderStart);
  }
  if (end !== undefined && pos(entry.styleAndLayoutStart) && end > entry.styleAndLayoutStart) {
    out.styleMs = round1(end - entry.styleAndLayoutStart);
  }
  if (pos(entry.firstUIEventTimestamp)) out.hadInput = true;
  const layout = (entry.scripts ?? []).reduce((t, s) => t + (pos(s.forcedStyleAndLayoutDuration) ? s.forcedStyleAndLayoutDuration : 0), 0);
  if (layout > 0) out.layoutMs = round1(layout);
  const top = [...(entry.scripts ?? [])].filter((s) => num(s.duration)).sort((a, b) => b.duration - a.duration).slice(0, 3);
  top.forEach((s, i) => {
    const n = `s${i + 1}`;
    const hasUrl = typeof s.sourceURL === "string" && s.sourceURL.length > 0;
    const isSame = hasUrl && Boolean(sameOrigin(s.sourceURL));
    const own = isSame ? scriptFile(s.sourceURL) : undefined;
    const file = own ?? (!hasUrl ? ANON_SCRIPT : isSame ? INLINE_SCRIPT : OTHER_SCRIPT);
    out[`${n}File`] = file;
    out[`${n}Fn`] = own
      ? (normalizeFnName(s.sourceFunctionName) ?? invokerToken(s.invoker))
      : file !== OTHER_SCRIPT ? invokerToken(s.invoker) : undefined;
    out[`${n}Inv`] = INVOKERS.has(s.invokerType ?? "") ? s.invokerType : "other";
    out[`${n}Ms`] = round1(s.duration);
  });
  return out;
}

export const chatterFactsProbesMod = lazyModule(() => import("./chatterFactsProbes"));
let probeRuntime: ChatterProbeRuntime | null = null;
export const probes: ProbeHooks = {
  bench: () => probeRuntime?.bench(),
  gpuRenderer: () => probeRuntime?.gpuRenderer(),
  idbRtt: () => (probeRuntime ? probeRuntime.idbRtt() : Promise.resolve(undefined)),
};

let started = false;
let perfLog: ChatterFactsDeps["perfLog"] = () => {};
let perfOpId: ChatterFactsDeps["perfOpId"] = (scope) => scope;
const sseStreams = new WeakMap<object, { up: boolean; lost: boolean }>();
let sseReconnects = 0;
let sseSince = 0;
let lastEpisodeAt = -Infinity;
let lastTick: { at: number; visible: boolean } | null = null;
let maxLate: number | null = null;
let persistAt = -Infinity;
let persistPending: { bytes: number; queries: number; t0: number } | null = null;

function flushSse(): void {
  const now = Date.now();
  perfLog(perfOpId("net.sse"), "net.sse", "done", { reconnects: sseReconnects, windowS: Math.round((now - sseSince) / 1000) });
  sseReconnects = 0;
  sseSince = now;
}

export function startChatterFacts(d: ChatterFactsDeps): void {
  if (started || typeof window === "undefined") return;
  started = true;
  ({ perfLog, perfOpId } = d);
  sseSince = Date.now();
  let lastInput = -Infinity;
  const stopInput = onUserInput(() => { lastInput = performance.now(); });
  setInterval(flushSse, SSE_EVERY_MS);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") lastTick = null; });
  d.perfBeforeUnload(() => { if (sseReconnects > 0) flushSse(); });
  const boot = (m: typeof import("./chatterFactsProbes")) => {
    probeRuntime = m.bootChatterFactsProbes(d, probes, () => lastInput, stopInput);
  };
  if (chatterFactsProbesMod.current) boot(chatterFactsProbesMod.current);
  else void chatterFactsProbesMod.preload().then(boot, () => { stopInput(); });
}

export function watchSse(stream: object, es: EventTarget): void {
  const s = sseStreams.get(stream) ?? { up: false, lost: false };
  sseStreams.set(stream, s);
  s.up = false;
  es.addEventListener("error", () => {
    if (s.up) s.lost = true;
    s.up = false;
  });
  es.addEventListener("open", () => {
    const now = Date.now();
    if (s.lost && now - lastEpisodeAt >= SSE_EPISODE_MS) {
      sseReconnects += 1;
      lastEpisodeAt = now;
    }
    s.up = true;
    s.lost = false;
  });
}

export function sseLost(stream: object): void {
  const s = sseStreams.get(stream);
  if (s?.up) s.lost = true;
}

export function noteTick(now: number, visible: boolean, intervalMs: number): void {
  if (lastTick && visible && lastTick.visible) maxLate = Math.max(maxLate ?? 0, now - lastTick.at - intervalMs);
  lastTick = { at: now, visible };
}

export function chatterStats(): ChatterFactsMeta {
  const late = maxLate;
  maxLate = null;
  return defined({ timerLateMs: late === null ? undefined : Math.round(Math.max(0, late)), ...probeRuntime?.stats() });
}

export function persistBody(client: { clientState: { queries: readonly unknown[] } }): string {
  const t0 = performance.now();
  const body = JSON.stringify(client);
  persistPending = { bytes: body.length, queries: client.clientState.queries.length, t0 };
  return body;
}

export function notePersisted(): void {
  const p = persistPending;
  persistPending = null;
  if (!p || !started) return;
  const writeMs = performance.now() - p.t0;
  const now = Date.now();
  const due = now - persistAt >= PERSIST_EVERY_MS;
  if (!due && writeMs <= PERSIST_SLOW_MS) return;
  if (due) persistAt = now;
  perfLog(perfOpId("cache.persist"), "cache.persist", "done", { bytes: p.bytes, queries: p.queries, writeMs: round1(writeMs) });
}
