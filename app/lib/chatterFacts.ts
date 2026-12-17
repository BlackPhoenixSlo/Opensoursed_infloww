import { onIdle, onUserInput } from "./idle";
import { uaFamily } from "./reloadCause";

type Meta = Record<string, unknown>;
type Deps = {
  perfLog: (opId: string, kind: string, phase: "done", meta?: Meta) => void;
  perfOpId: (scope: string) => string;
  perfBeforeUnload: (fn: () => void) => unknown;
};
type Hints = { platform?: string; architecture?: string; bitness?: string };
type UaData = { platform?: string; getHighEntropyValues?: (keys: string[]) => Promise<Hints> };
type Connection = { type?: string; effectiveType?: string; downlink?: number; rtt?: number; saveData?: boolean };
type Nav = Navigator & {
  userAgentData?: UaData;
  connection?: Connection;
  deviceMemory?: number;
  getBattery?: () => Promise<{ charging: boolean }>;
};
type Script = {
  duration: number;
  sourceURL?: string;
  sourceFunctionName?: string;
  invoker?: string;
  invokerType?: string;
  forcedStyleAndLayoutDuration?: number;
};
type NavTiming = Partial<Pick<PerformanceNavigationTiming,
  "connectStart" | "connectEnd" | "secureConnectionStart" | "domainLookupStart" | "domainLookupEnd" | "nextHopProtocol">>;
type PressureRecord = { state?: string };
type PressureObs = { observe(source: string): Promise<void>; disconnect(): void };
type PressureCtor = new (cb: (records: PressureRecord[]) => void) => PressureObs;
type Machine = { at: number; benchMs?: number; gpu?: string; idbRttMs?: number };
type Idle = { timeRemaining(): number };

const SSE_EVERY_MS = 3_600_000;
const DOCS_EVERY_MS = 60_000;
const PERSIST_EVERY_MS = 300_000;
const PERSIST_SLOW_MS = 50;
const NET_IDLE_TIMEOUT_MS = 10_000;
const ROW_BY_MS = 60_000;
const QUIET_MS = 5_000;
const IDLE_NEED_MS = 35;
const IDLE_RETRY_MS = 1_000;
const NO_IDLE_API_DELAY_MS = 5_000;
const BENCH_LOOPS = 3_000_000;
const BENCH_CHUNK = 16_384;
const BENCH_BOX_MS = 30;
const IDB_DEADLINE_MS = 2_000;
const LIVEZ_DEADLINE_MS = 3_000;
const LATE_ENTRY_MS = 1_000;
const RTT_PROBES = 3;
const RTT_MIN_SAMPLES = 2;
const MIN_THROUGHPUT_BYTES = 200_000;
const SSE_EPISODE_MS = 10_000;
const MACHINE_KEY = "oi-machine";
const MACHINE_LOCK = "oi-machine-probe";
const MACHINE_TTL_MS = 600_000;
const OTHER_SCRIPT = "external.js";
const ANON_SCRIPT = "anonymous.js";
const INLINE_SCRIPT = "inline.js";
const DOC_LOCK = "oi-doc:";
const MB = 1_048_576;
const PRESSURE = ["nominal", "fair", "serious", "critical"];

const round1 = (n: number) => Math.round(n * 10) / 10;
const num = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const pos = (v: unknown): v is number => num(v) && v > 0;
const nav = (): Nav | undefined => (typeof navigator === "undefined" ? undefined : navigator as Nav);

const GPU: readonly [RegExp, string][] = [
  [/swiftshader|llvmpipe|softpipe|microsoft basic render|software/i, "software"],
  [/nvidia|geforce|quadro/i, "nvidia"],
  [/\bamd\b|radeon|\bati\b/i, "amd"],
  [/intel/i, "intel"],
  [/apple/i, "apple"],
  [/mali|adreno|powervr|qualcomm|videocore|\barm\b/i, "arm"],
];

export function gpuClass(renderer: string): string {
  return GPU.find(([re]) => re.test(renderer))?.[1] ?? "other";
}

const OS: readonly [RegExp, string][] = [
  [/windows/i, "windows"],
  [/iphone|ipad|ipod|^ios$/i, "ios"],
  [/mac/i, "macos"],
  [/android/i, "android"],
  [/cros|chrome ?os/i, "chromeos"],
  [/linux/i, "linux"],
];

export function osClass(platform: string): string {
  return OS.find(([re]) => re.test(platform))?.[1] ?? "other";
}

export function archClass(arch: string): string {
  return arch === "x86" || arch === "arm" ? arch : "other";
}

export function deviceClass(os: string | undefined, screenW: number | undefined): "mobile" | "tablet" | "desktop" {
  if (os === "ios" || os === "android") return screenW != null && screenW >= 768 ? "tablet" : "mobile";
  if (screenW != null && screenW < 768) return "mobile";
  return "desktop";
}

const MAJOR: Record<string, RegExp> = {
  samsung: /SamsungBrowser\/(\d+)/,
  edge: /Edg(?:e|A|iOS)?\/(\d+)/,
  opera: /OPR\/(\d+)/,
  firefox: /(?:Firefox|FxiOS)\/(\d+)/,
  chrome: /(?:Chrome|CriOS)\/(\d+)/,
  safari: /Version\/(\d+)/,
};

export function browserMajor(ua: string): number | undefined {
  const m = MAJOR[uaFamily(ua)]?.exec(ua);
  return m ? Number(m[1]) : undefined;
}

export function shellVer(version: unknown): number | undefined {
  const m = typeof version === "string" ? /^(\d+)\.(\d+)\.(\d+)/.exec(version) : null;
  if (!m || Number(m[2]) > 99 || Number(m[3]) > 99) return undefined;
  return Number(m[1]) * 10_000 + Number(m[2]) * 100 + Number(m[3]);
}

export function shellFacts(): Meta {
  const s = typeof window === "undefined" ? undefined : window.fasttShell;
  if (s?.isDesktop === true) {
    return { shell: "desktop", shellVer: shellVer(s.version), hwAccel: typeof s.hwAccel === "boolean" ? s.hwAccel : undefined };
  }
  let installed = false;
  try { installed = window.matchMedia("(display-mode: standalone)").matches; } catch { }
  return { shell: installed ? "installed" : "tab" };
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

export function syncFacts(): Meta {
  const n = nav();
  const scr = typeof screen === "undefined" ? undefined : screen;
  return {
    browserMajor: n ? browserMajor(n.userAgent) : undefined,
    ...shellFacts(),
    cores: n && Number.isSafeInteger(n.hardwareConcurrency) && n.hardwareConcurrency > 0 ? n.hardwareConcurrency : undefined,
    memGb: pos(n?.deviceMemory) ? n.deviceMemory : undefined,
    screenW: scr && Number.isSafeInteger(scr.width) && scr.width > 0 ? scr.width : undefined,
    screenH: scr && Number.isSafeInteger(scr.height) && scr.height > 0 ? scr.height : undefined,
    dpr: typeof window !== "undefined" && pos(window.devicePixelRatio) ? window.devicePixelRatio : undefined,
  };
}

export function bench(): number | undefined {
  const t0 = performance.now();
  let x = 1;
  let s = 0;
  let done = 0;
  let took = 0;
  while (done < BENCH_LOOPS && took < BENCH_BOX_MS) {
    for (let i = 0; i < BENCH_CHUNK; i++) {
      x = (x * 1103515245 + 12345) | 0;
      s += Math.sqrt(x >>> 8);
    }
    done += BENCH_CHUNK;
    took = performance.now() - t0;
  }
  return took > 0 ? round1((took * BENCH_LOOPS) / done) + (s < 0 ? 1 : 0) : undefined;
}

export function gpuRenderer(): string | undefined {
  let gl: WebGLRenderingContext | null = null;
  try {
    gl = document.createElement("canvas").getContext("webgl") as WebGLRenderingContext | null;
    if (!gl) return undefined;
    const ext = gl.getExtension("WEBGL_debug_renderer_info");
    const r = gl.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER);
    return typeof r === "string" && r ? r : undefined;
  } catch {
    return undefined;
  } finally {
    try { gl?.getExtension("WEBGL_lose_context")?.loseContext(); } catch { }
  }
}

export async function hintFacts(): Promise<Meta> {
  const n = nav();
  const ua = n?.userAgentData;
  let h: Hints = {};
  try { h = (await ua?.getHighEntropyValues?.(["platform", "architecture", "bitness"])) ?? {}; } catch { }
  const platform = h.platform || ua?.platform || n?.userAgent || "";
  const bits = Number(h.bitness);
  return {
    os: platform ? osClass(platform) : undefined,
    arch: h.architecture ? archClass(h.architecture) : undefined,
    bits: Number.isSafeInteger(bits) && bits > 0 ? bits : undefined,
  };
}

export function idbRtt(): Promise<number | undefined> {
  if (typeof indexedDB === "undefined") return Promise.resolve(undefined);
  return new Promise((resolve) => {
    let db: IDBDatabase | undefined;
    let settled = false;
    const finish = (v?: number) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try { db?.close(); } catch { }
      resolve(v);
    };
    const timer = setTimeout(() => finish(), IDB_DEADLINE_MS);
    try {
      const req = indexedDB.open("oi-probe", 1);
      req.onupgradeneeded = () => req.result.createObjectStore("p");
      req.onerror = req.onblocked = () => finish();
      req.onsuccess = () => {
        db = req.result;
        if (settled) return db.close();
        try {
          const t0 = performance.now();
          const tx = db.transaction("p", "readwrite");
          tx.objectStore("p").put(1, "k");
          tx.objectStore("p").delete("k");
          tx.oncomplete = () => finish(round1(performance.now() - t0));
          tx.onerror = tx.onabort = () => finish();
        } catch {
          finish();
        }
      };
    } catch {
      finish();
    }
  });
}

async function charging(): Promise<boolean | undefined> {
  try {
    const b = await nav()?.getBattery?.();
    return typeof b?.charging === "boolean" ? b.charging : undefined;
  } catch {
    return undefined;
  }
}

const CONN_TYPES = new Set(["wifi", "ethernet", "cellular", "none", "other", "unknown"]);

export function connectionFacts(): Meta {
  const c = nav()?.connection;
  if (!c) return {};
  return {
    type: typeof c.type === "string" ? (CONN_TYPES.has(c.type) ? c.type : "other") : undefined,
    effectiveType: c.effectiveType,
    downlinkMbps: pos(c.downlink) ? c.downlink : undefined,
    rttMs: pos(c.rtt) ? c.rtt : undefined,
    saveData: typeof c.saveData === "boolean" ? c.saveData : undefined,
  };
}

export function protoClass(p: string): string {
  return p === "h2" || p === "http/1.1" ? p : /^h3\b/.test(p) ? "h3" : "other";
}

const span = (from: unknown, to: unknown) => (pos(from) && num(to) && to > from ? round1(to - from) : undefined);

export function navTimingFacts(e: NavTiming | undefined): Meta {
  if (!e) return {};
  return {
    connectMs: span(e.connectStart, e.connectEnd),
    tlsMs: span(e.secureConnectionStart, e.connectEnd),
    dnsMs: span(e.domainLookupStart, e.domainLookupEnd),
    proto: typeof e.nextHopProtocol === "string" && e.nextHopProtocol ? protoClass(e.nextHopProtocol) : undefined,
  };
}

function navEntry(): NavTiming | undefined {
  try { return performance.getEntriesByType("navigation")[0] as NavTiming | undefined; } catch { return undefined; }
}

export async function storageFacts(): Promise<Meta> {
  try {
    const { quota, usage } = (await nav()?.storage?.estimate?.()) ?? {};
    return pos(quota) && num(usage) ? { storageQuotaLeftMb: Math.max(0, Math.round((quota - usage) / MB)) } : {};
  } catch {
    return {};
  }
}

export function watchPressure() {
  const Ctor = (globalThis as { PressureObserver?: PressureCtor }).PressureObserver;
  let worst = -1;
  let now = -1;
  try {
    if (!Ctor) return () => ({});
    const po = new Ctor((records) => {
      for (const r of records) {
        const i = PRESSURE.indexOf(r.state ?? "");
        if (i < 0) continue;
        now = i;
        worst = Math.max(worst, i);
      }
    });
    po.observe("cpu").catch(() => undefined);
  } catch {
    return () => ({});
  }
  return (): Meta => {
    const out = { cpuPressure: PRESSURE[worst], cpuPressureNow: PRESSURE[now] };
    worst = now;
    return out;
  };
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

export function throughput(entries: readonly PerformanceEntry[]): Meta {
  const spans: [number, number][] = [];
  let bytes = 0;
  for (const e of entries as readonly PerformanceResourceTiming[]) {
    if (!(e.transferSize > 0) || !(e.responseEnd > e.responseStart)) continue;
    if (!sameOrigin(e.name)?.pathname.startsWith("/_next/static/")) continue;
    bytes += e.transferSize;
    spans.push([e.responseStart, e.responseEnd]);
  }
  if (bytes === 0) return {};
  spans.sort((p, q) => p[0] - q[0]);
  let ms = 0;
  let [from, to] = spans[0];
  for (const [a, b] of spans) {
    if (a > to) {
      ms += to - from;
      from = a;
    }
    to = Math.max(to, b);
  }
  ms += to - from;
  return { probeBytes: bytes, downKbps: bytes >= MIN_THROUGHPUT_BYTES ? Math.round((bytes * 8) / ms) : undefined };
}

export function median(xs: number[]): number | undefined {
  if (xs.length === 0) return undefined;
  const s = [...xs].sort((a, b) => a - b);
  const mid = s.length >> 1;
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

function watchEntry(url: string) {
  let found: PerformanceResourceTiming | undefined;
  let wake = () => {};
  let po: PerformanceObserver | undefined;
  try {
    po = new PerformanceObserver((list) => {
      found = (list.getEntriesByName(url).at(-1) as PerformanceResourceTiming | undefined) ?? found;
      if (found) wake();
    });
    po.observe({ type: "resource" });
  } catch {
    po = undefined;
  }
  const entry = async () => {
    found ??= performance.getEntriesByName(url).at(-1) as PerformanceResourceTiming | undefined;
    if (!found && po) {
      await new Promise<void>((r) => {
        const t = setTimeout(r, LATE_ENTRY_MS);
        wake = () => { clearTimeout(t); r(); };
      });
    }
    return found;
  };
  return { entry, stop: () => po?.disconnect() };
}

async function livezSample(i: number): Promise<number | undefined> {
  const url = new URL(`/livez?rtt=${i}`, window.location.href).href;
  const ac = typeof AbortController === "function" ? new AbortController() : undefined;
  const timer = setTimeout(() => ac?.abort(), LIVEZ_DEADLINE_MS);
  const watch = watchEntry(url);
  try {
    const r = await fetch(url, { cache: "no-store", signal: ac?.signal });
    if (!r.ok) return undefined;
    await r.text?.();
    const e = await watch.entry();
    const reused = e && e.connectEnd === e.connectStart;
    return reused && e.requestStart > 0 && e.responseStart >= e.requestStart ? e.responseStart - e.requestStart : undefined;
  } catch {
    return undefined;
  } finally {
    clearTimeout(timer);
    watch.stop();
  }
}

export async function relayRtt(): Promise<number | undefined> {
  if (typeof fetch !== "function") return undefined;
  const rtts: number[] = [];
  for (let i = 0; i < RTT_PROBES; i++) {
    const rtt = await livezSample(i);
    if (rtt !== undefined) rtts.push(rtt);
  }
  return rtts.length >= RTT_MIN_SAMPLES ? round1(median(rtts) as number) : undefined;
}

export async function netFacts(): Promise<Meta> {
  const relayRttMs = await relayRtt();
  let loaded: PerformanceEntry[] = [];
  try { loaded = performance.getEntriesByType("resource"); } catch { }
  return { ...connectionFacts(), ...navTimingFacts(navEntry()), relayRttMs, ...throughput(loaded) };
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
): Meta {
  const out: Meta = {};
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

function defined(meta: Meta): Meta {
  return Object.fromEntries(Object.entries(meta).filter(([, v]) => v !== undefined));
}

export const probes = { bench, gpuRenderer, idbRtt };

let started = false;
let perfLog: Deps["perfLog"] = () => {};
let perfOpId: Deps["perfOpId"] = (scope) => scope;
const sseStreams = new WeakMap<object, { up: boolean; lost: boolean }>();
let sseReconnects = 0;
let sseSince = 0;
let lastEpisodeAt = -Infinity;
let lastTick: { at: number; visible: boolean } | null = null;
let maxLate: number | null = null;
let docsOpen: number | undefined;
let docsAt = -Infinity;
let persistAt = -Infinity;
let persistPending: { bytes: number; queries: number; t0: number } | null = null;
let lastInput = -Infinity;
let machineSent = false;
let machineLock: AbortController | undefined;
let pressure: () => Meta = () => ({});

function afterPaint(cb: () => void): void {
  const next = () => setTimeout(cb, 0);
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(next);
  else next();
}

function inIdle<T>(work: () => T): Promise<T | undefined> {
  return new Promise((resolve) => {
    const attempt = (d?: Idle) => {
      if (machineSent) return resolve(undefined);
      const quietIn = QUIET_MS - (performance.now() - lastInput);
      const busy = document.visibilityState === "hidden" || quietIn > 0 || (d !== undefined && d.timeRemaining() < IDLE_NEED_MS);
      if (busy) return void setTimeout(schedule, Math.max(quietIn, IDLE_RETRY_MS));
      resolve(work());
    };
    const schedule = () => {
      if (typeof requestIdleCallback === "function") requestIdleCallback(attempt);
      else setTimeout(attempt, NO_IDLE_API_DELAY_MS);
    };
    schedule();
  });
}

function sharedMachine(): Machine | undefined {
  try {
    const m = JSON.parse(localStorage.getItem(MACHINE_KEY) ?? "null") as Machine | null;
    return m && num(m.at) && Date.now() - m.at < MACHINE_TTL_MS ? m : undefined;
  } catch {
    return undefined;
  }
}

async function measureMachine(): Promise<Machine | undefined> {
  const benchMs = await inIdle(() => probes.bench());
  const renderer = await inIdle(() => probes.gpuRenderer());
  if (machineSent) return undefined;
  const m: Machine = { at: Date.now(), benchMs, gpu: renderer ? gpuClass(renderer) : undefined, idbRttMs: await probes.idbRtt() };
  try { localStorage.setItem(MACHINE_KEY, JSON.stringify(m)); } catch { }
  return m;
}

function machineFacts(): Promise<Machine | undefined> {
  const hit = sharedMachine();
  if (hit) return Promise.resolve(hit);
  const locks = nav()?.locks;
  if (!locks || typeof AbortController !== "function") return measureMachine();
  machineLock = new AbortController();
  const held = locks.request(MACHINE_LOCK, { signal: machineLock.signal }, () => sharedMachine() ?? measureMachine());
  return (held as Promise<Machine | undefined>).catch(() => undefined);
}

function startMachine(beforeUnload: Deps["perfBeforeUnload"]): void {
  const known: Meta = syncFacts();
  const stopInput = onUserInput(() => { lastInput = performance.now(); });
  let stopUnload: (() => void) | undefined;
  const send = () => {
    if (machineSent) return;
    machineSent = true;
    clearTimeout(deadline);
    stopInput();
    stopUnload?.();
    machineLock?.abort();
    const cls = deviceClass(typeof known.os === "string" ? known.os : undefined, typeof known.screenW === "number" ? known.screenW : undefined);
    perfLog(perfOpId("tab.machine"), "tab.machine", "done", defined({ ...known, deviceClass: cls, ...heap() }));
  };
  const maybeOff = beforeUnload(send);
  if (typeof maybeOff === "function") stopUnload = maybeOff as () => void;
  const deadline = setTimeout(send, ROW_BY_MS);
  void Promise.all([
    hintFacts().then((h) => { Object.assign(known, h); }),
    charging().then((c) => { known.charging = c; }),
    storageFacts().then((st) => { Object.assign(known, st); }),
    new Promise<void>((r) => afterPaint(r)).then(machineFacts).then((m) => { if (m) Object.assign(known, { benchMs: m.benchMs, gpu: m.gpu, idbRttMs: m.idbRttMs }); }),
  ]).then(send, send);
}

function flushSse(): void {
  const now = Date.now();
  perfLog(perfOpId("net.sse"), "net.sse", "done", { reconnects: sseReconnects, windowS: Math.round((now - sseSince) / 1000) });
  sseReconnects = 0;
  sseSince = now;
}

function queryDocs(): void {
  docsAt = Date.now();
  nav()?.locks?.query().then((s) => {
    docsOpen = (s.held ?? []).filter((l) => l.name?.startsWith(DOC_LOCK)).length;
  }, () => undefined);
}

function holdDocLock(): void {
  const locks = nav()?.locks;
  const uuid = globalThis.crypto?.randomUUID?.();
  if (!locks || !uuid) return;
  locks.request(`${DOC_LOCK}${uuid}`, () => {
    queryDocs();
    return new Promise<void>(() => {});
  }).catch(() => undefined);
}

export function startChatterFacts(d: Deps): void {
  if (started || typeof window === "undefined") return;
  started = true;
  ({ perfLog, perfOpId } = d);
  sseSince = Date.now();
  holdDocLock();
  pressure = watchPressure();
  startMachine(d.perfBeforeUnload);
  afterPaint(() => onIdle(() => {
    void netFacts().then((net) => perfLog(perfOpId("net.probe"), "net.probe", "done", defined(net)), () => undefined);
  }, NET_IDLE_TIMEOUT_MS));
  setInterval(flushSse, SSE_EVERY_MS);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") lastTick = null; });
  d.perfBeforeUnload(() => { if (sseReconnects > 0) flushSse(); });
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

export function chatterStats(): Meta {
  const late = maxLate;
  maxLate = null;
  if (started && Date.now() - docsAt >= DOCS_EVERY_MS) queryDocs();
  return defined({ timerLateMs: late === null ? undefined : Math.round(Math.max(0, late)), docsOpen, ...pressure() });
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
