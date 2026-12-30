import { onIdle } from "./idle";
import { uaFamily } from "./reloadCause";
import type { ChatterFactsDeps, ChatterFactsMeta, ChatterProbeRuntime, ProbeHooks } from "./chatterFacts";
import { defined, heap } from "./chatterFacts";

type Hints = { platform?: string; architecture?: string; bitness?: string };
type UaData = { platform?: string; getHighEntropyValues?: (keys: string[]) => Promise<Hints> };
type Connection = { type?: string; effectiveType?: string; downlink?: number; rtt?: number; saveData?: boolean };
type Nav = Navigator & {
  userAgentData?: UaData;
  connection?: Connection;
  deviceMemory?: number;
  getBattery?: () => Promise<{ charging: boolean }>;
};
type NavTiming = Partial<Pick<PerformanceNavigationTiming,
  "connectStart" | "connectEnd" | "secureConnectionStart" | "domainLookupStart" | "domainLookupEnd" | "nextHopProtocol">>;
type PressureRecord = { state?: string };
type PressureObs = { observe(source: string): Promise<void>; disconnect(): void };
type PressureCtor = new (cb: (records: PressureRecord[]) => void) => PressureObs;
type Machine = { at: number; benchMs?: number; gpu?: string; idbRttMs?: number };
type Idle = { timeRemaining(): number };

const DOCS_EVERY_MS = 60_000;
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
const MACHINE_KEY = "oi-machine";
const MACHINE_LOCK = "oi-machine-probe";
const MACHINE_TTL_MS = 600_000;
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

export function shellFacts(): ChatterFactsMeta {
  const s = typeof window === "undefined" ? undefined : window.fasttShell;
  if (s?.isDesktop === true) {
    return { shell: "desktop", shellVer: shellVer(s.version), hwAccel: typeof s.hwAccel === "boolean" ? s.hwAccel : undefined };
  }
  let installed = false;
  try { installed = window.matchMedia("(display-mode: standalone)").matches; } catch { }
  return { shell: installed ? "installed" : "tab" };
}

export function syncFacts(): ChatterFactsMeta {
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

export async function hintFacts(): Promise<ChatterFactsMeta> {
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

export function connectionFacts(): ChatterFactsMeta {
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

export function navTimingFacts(e: NavTiming | undefined): ChatterFactsMeta {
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

export async function storageFacts(): Promise<ChatterFactsMeta> {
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
  return (): ChatterFactsMeta => {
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

export function throughput(entries: readonly PerformanceEntry[]): ChatterFactsMeta {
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

export async function netFacts(): Promise<ChatterFactsMeta> {
  const relayRttMs = await relayRtt();
  let loaded: PerformanceEntry[] = [];
  try { loaded = performance.getEntriesByType("resource"); } catch { }
  return { ...connectionFacts(), ...navTimingFacts(navEntry()), relayRttMs, ...throughput(loaded) };
}

function afterPaint(cb: () => void): void {
  const next = () => setTimeout(cb, 0);
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(next);
  else next();
}

export function bootChatterFactsProbes(d: ChatterFactsDeps, hooks: ProbeHooks, getLastInput: () => number, stopInput: () => void): ChatterProbeRuntime {
  let docsOpen: number | undefined;
  let docsAt = -Infinity;
  let machineSent = false;
  let machineLock: AbortController | undefined;

  const inIdle = <T,>(work: () => T): Promise<T | undefined> =>
    new Promise((resolve) => {
      const attempt = (idle?: Idle) => {
        if (machineSent) return resolve(undefined);
        const quietIn = QUIET_MS - (performance.now() - getLastInput());
        const busy = document.visibilityState === "hidden" || quietIn > 0 || (idle !== undefined && idle.timeRemaining() < IDLE_NEED_MS);
        if (busy) return void setTimeout(schedule, Math.max(quietIn, IDLE_RETRY_MS));
        resolve(work());
      };
      const schedule = () => {
        if (typeof requestIdleCallback === "function") requestIdleCallback(attempt);
        else setTimeout(attempt, NO_IDLE_API_DELAY_MS);
      };
      schedule();
    });

  const sharedMachine = (): Machine | undefined => {
    try {
      const m = JSON.parse(localStorage.getItem(MACHINE_KEY) ?? "null") as Machine | null;
      return m && num(m.at) && Date.now() - m.at < MACHINE_TTL_MS ? m : undefined;
    } catch {
      return undefined;
    }
  };

  const measureMachine = async (): Promise<Machine | undefined> => {
    const benchMs = await inIdle(() => hooks.bench());
    const renderer = await inIdle(() => hooks.gpuRenderer());
    if (machineSent) return undefined;
    const m: Machine = { at: Date.now(), benchMs, gpu: renderer ? gpuClass(renderer) : undefined, idbRttMs: await hooks.idbRtt() };
    try { localStorage.setItem(MACHINE_KEY, JSON.stringify(m)); } catch { }
    return m;
  };

  const machineFacts = (): Promise<Machine | undefined> => {
    const hit = sharedMachine();
    if (hit) return Promise.resolve(hit);
    const locks = nav()?.locks;
    if (!locks || typeof AbortController !== "function") return measureMachine();
    machineLock = new AbortController();
    const held = locks.request(MACHINE_LOCK, { signal: machineLock.signal }, () => sharedMachine() ?? measureMachine());
    return (held as Promise<Machine | undefined>).catch(() => undefined);
  };

  const queryDocs = (): void => {
    docsAt = Date.now();
    nav()?.locks?.query().then((s) => {
      docsOpen = (s.held ?? []).filter((l) => l.name?.startsWith(DOC_LOCK)).length;
    }, () => undefined);
  };

  const holdDocLock = (): void => {
    const locks = nav()?.locks;
    const uuid = globalThis.crypto?.randomUUID?.();
    if (!locks || !uuid) return;
    locks.request(`${DOC_LOCK}${uuid}`, () => {
      queryDocs();
      return new Promise<void>(() => {});
    }).catch(() => undefined);
  };

  const startMachine = (): void => {
    const known: ChatterFactsMeta = syncFacts();
    let stopUnload: (() => void) | undefined;
    const send = () => {
      if (machineSent) return;
      machineSent = true;
      clearTimeout(deadline);
      stopInput();
      stopUnload?.();
      machineLock?.abort();
      const cls = deviceClass(typeof known.os === "string" ? known.os : undefined, typeof known.screenW === "number" ? known.screenW : undefined);
      d.perfLog(d.perfOpId("tab.machine"), "tab.machine", "done", defined({ ...known, deviceClass: cls, ...heap() }));
    };
    const maybeOff = d.perfBeforeUnload(send);
    if (typeof maybeOff === "function") stopUnload = maybeOff as () => void;
    const deadline = setTimeout(send, ROW_BY_MS);
    void Promise.all([
      hintFacts().then((h) => { Object.assign(known, h); }),
      charging().then((c) => { known.charging = c; }),
      storageFacts().then((st) => { Object.assign(known, st); }),
      new Promise<void>((r) => afterPaint(r)).then(machineFacts).then((m) => { if (m) Object.assign(known, { benchMs: m.benchMs, gpu: m.gpu, idbRttMs: m.idbRttMs }); }),
    ]).then(send, send);
  };

  const pressure = watchPressure();
  holdDocLock();
  startMachine();
  afterPaint(() => onIdle(() => {
    void netFacts().then((net) => d.perfLog(d.perfOpId("net.probe"), "net.probe", "done", defined(net)), () => undefined);
  }, NET_IDLE_TIMEOUT_MS));

  return {
    bench,
    gpuRenderer,
    idbRtt,
    stats: () => {
      if (Date.now() - docsAt >= DOCS_EVERY_MS) queryDocs();
      return { docsOpen, ...pressure() };
    },
  };
}
