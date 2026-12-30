import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { memoryStore } from "./perfOutbox";
import { RETRY_MAX_MS, STALE_MS, TICK_MS } from "./eventBusReducer";

type Facts = typeof import("./chatterFactsProbes") & typeof import("./chatterFacts");
type Call = [opId: string, kind: string, phase: string, meta: Record<string, unknown>];

const T0 = 1_767_225_600_000;
const CHROME_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
const RENDERER = "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)";
const ORIGIN = "http://localhost:3000";
const STATIC = `${ORIGIN}/_next/static/chunks`;
let visibility: DocumentVisibilityState = "visible";

async function load(): Promise<Facts> {
  vi.resetModules();
  const [probesMod, factsMod] = await Promise.all([import("./chatterFactsProbes"), import("./chatterFacts")]);
  return { ...probesMod, ...factsMod };
}

function setNav(key: string, value: unknown): void {
  Object.defineProperty(navigator, key, { configurable: true, value });
}

const NAV_KEYS = ["userAgent", "userAgentData", "connection", "deviceMemory", "getBattery", "hardwareConcurrency", "locks", "storage"];
const NAV_TIMING = { domainLookupStart: 2, domainLookupEnd: 14.5, connectStart: 14.5, secureConnectionStart: 40, connectEnd: 66, nextHopProtocol: "h2" };
const GB = 1_073_741_824;

function pressureFeed() {
  const live: ((r: { state: string }[]) => void)[] = [];
  const made = vi.fn();
  const disconnect = vi.fn();
  class Ctor {
    constructor(private cb: (r: { state: string }[]) => void) { made(); }
    async observe() { live.push(this.cb); }
    disconnect() { disconnect(); }
  }
  return { Ctor, made, disconnect, push: (...states: string[]) => { for (const cb of live) cb(states.map((state) => ({ state }))); } };
}

function fakeIdb() {
  return {
    open: () => {
      const req: Record<string, unknown> = {};
      const db = {
        createObjectStore: () => undefined,
        close: () => undefined,
        transaction: () => {
          const tx: Record<string, unknown> = { objectStore: () => ({ put: () => ({ result: undefined }), delete: () => undefined }) };
          setTimeout(() => (tx.oncomplete as () => void)?.(), 3);
          return tx;
        },
      };
      req.result = db;
      setTimeout(() => (req.onsuccess as () => void)?.(), 0);
      return req;
    },
  };
}

function fakeGl(renderer: string) {
  return {
    RENDERER: 1,
    getExtension: (n: string) => (n === "WEBGL_debug_renderer_info" ? { UNMASKED_RENDERER_WEBGL: 2 } : { loseContext: () => undefined }),
    getParameter: (p: number) => (p === 2 ? renderer : "WebKit WebGL"),
  };
}

function stubMachine(): void {
  setNav("userAgent", CHROME_UA);
  setNav("hardwareConcurrency", 8);
  setNav("deviceMemory", 8);
  setNav("userAgentData", {
    platform: "Windows",
    getHighEntropyValues: async () => ({ platform: "Windows", architecture: "x86", bitness: "64" }),
  });
  setNav("getBattery", async () => ({ charging: true }));
  setNav("connection", { type: "wifi", effectiveType: "4g", downlink: 10, rtt: 50, saveData: false });
  setNav("storage", { estimate: async () => ({ quota: 20 * GB, usage: 0.5 * GB }) });
  Object.defineProperty(window, "fasttShell", { configurable: true, value: { isDesktop: true, version: "1.2.3", hwAccel: false } });
  Object.defineProperty(window, "devicePixelRatio", { configurable: true, value: 1.25 });
  vi.stubGlobal("screen", { width: 1920, height: 1080 });
  Object.defineProperty(performance, "memory", { configurable: true, value: { usedJSHeapSize: 120.5 * 1_048_576, jsHeapSizeLimit: 4096 * 1_048_576 } });
  vi.stubGlobal("indexedDB", fakeIdb());
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(fakeGl(RENDERER) as never);
  vi.spyOn(performance, "getEntriesByName").mockImplementation((name) =>
    [{ name, connectStart: 5, connectEnd: 5, requestStart: 10, responseStart: 98.5 }] as unknown as PerformanceEntryList);
  const realByType = performance.getEntriesByType.bind(performance);
  vi.spyOn(performance, "getEntriesByType").mockImplementation((type) => type === "resource"
    ? [
      { name: `${STATIC}/a.js`, transferSize: 150_000, responseStart: 100, responseEnd: 200 },
      { name: `${STATIC}/b.js`, transferSize: 100_000, responseStart: 150, responseEnd: 250 },
      { name: `${ORIGIN}/api/inbox`, transferSize: 900_000, responseStart: 0, responseEnd: 50 },
      { name: `${STATIC}/c.js`, transferSize: 0, responseStart: 0, responseEnd: 80 },
    ] as unknown as PerformanceEntryList
    : type === "navigation" ? [NAV_TIMING] as unknown as PerformanceEntryList : realByType(type));
}

function okFetch() {
  return vi.fn(async (_url: string, _init?: RequestInit) => ({ ok: true, status: 200, headers: new Headers(), text: async () => "", json: async () => ({}) }));
}

function fakeLocks() {
  const tails = new Map<string, Promise<unknown>>();
  const held: { name: string }[] = [];
  const request = vi.fn((name: string, a: unknown, b?: unknown) => {
    const cb = (typeof a === "function" ? a : b) as (l: unknown) => unknown;
    const signal = typeof a === "function" ? undefined : (a as { signal?: AbortSignal }).signal;
    const run = (tails.get(name) ?? Promise.resolve()).then(async () => {
      if (signal?.aborted) throw new DOMException("aborted", "AbortError");
      const lock = { name };
      held.push(lock);
      try { return await cb(lock); } finally { held.splice(held.indexOf(lock), 1); }
    });
    tails.set(name, run.catch(() => undefined));
    return run;
  });
  return { request, query: vi.fn(async () => ({ held: [...held] })) };
}

function stubProbes(f: Pick<Facts, "probes">) {
  return {
    bench: vi.spyOn(f.probes, "bench").mockReturnValue(41.2),
    gpu: vi.spyOn(f.probes, "gpuRenderer").mockReturnValue(RENDERER),
    idb: vi.spyOn(f.probes, "idbRtt").mockResolvedValue(4.2),
  };
}

function spyDeps() {
  const calls: Call[] = [];
  const unload: (() => void)[] = [];
  let n = 0;
  return {
    calls,
    unload,
    deps: {
      perfLog: (opId: string, kind: string, phase: "done", meta?: Record<string, unknown>) => { calls.push([opId, kind, phase, meta ?? {}]); },
      perfOpId: (scope: string) => `${scope}:${++n}:ab`,
      perfBeforeUnload: (fn: () => void) => { unload.push(fn); },
    },
    of: (kind: string) => calls.filter((c) => c[1] === kind).map((c) => c[3]),
  };
}

beforeEach(() => {
  vi.useFakeTimers({ now: T0 });
  vi.stubGlobal("fetch", vi.fn(async () => ({ status: 200, headers: new Headers(), json: async () => ({}) })));
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
  vi.stubGlobal("requestIdleCallback", (cb: IdleRequestCallback) => setTimeout(() => cb({ didTimeout: false, timeRemaining: () => 50 }), 0));  vi.stubGlobal("cancelIdleCallback", (id: number) => clearTimeout(id));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  for (const k of NAV_KEYS) Reflect.deleteProperty(navigator, k);
  for (const k of ["fasttShell", "devicePixelRatio"]) Reflect.deleteProperty(window, k);
  Reflect.deleteProperty(performance, "memory");
  Reflect.deleteProperty(document, "visibilityState");
  sessionStorage.clear();
  localStorage.clear();
});

describe("pure mappings", () => {
  it.each([
    ["ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), SwiftShader driver)", "software"],
    ["llvmpipe (LLVM 15.0.7, 256 bits)", "software"],
    ["ANGLE (Microsoft, Microsoft Basic Render Driver Direct3D11 vs_5_0 ps_5_0, D3D11)", "software"],
    [RENDERER, "nvidia"],
    ["ANGLE (AMD, AMD Radeon RX 6700 XT Direct3D11 vs_5_0 ps_5_0, D3D11)", "amd"],
    ["ANGLE (Intel, Intel(R) UHD Graphics 620 Direct3D11 vs_5_0 ps_5_0, D3D11)", "intel"],
    ["Apple M1", "apple"],
    ["Mali-G78", "arm"],
    ["Adreno (TM) 730", "arm"],
    ["Some Future GPU", "other"],
  ])("gpu %s → %s", async (renderer, want) => {
    expect((await load()).gpuClass(renderer)).toBe(want);
  });

  it.each([
    ["Windows", "windows"], ["macOS", "macos"], ["Linux", "linux"], ["Chrome OS", "chromeos"], ["Chromium OS", "other"],
    ["Android", "android"], ["iOS", "ios"], ["Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)", "ios"],
    ["Mozilla/5.0 (X11; CrOS x86_64 14541.0.0)", "chromeos"], ["Mozilla/5.0 (Linux; Android 14; Pixel 8)", "android"],
    ["", "other"],
  ])("os %j → %s", async (platform, want) => {
    expect((await load()).osClass(platform)).toBe(want);
  });

  it("client hints → os / arch / bits; arch outside x86/arm → other", async () => {
    const f = await load();
    setNav("userAgentData", { platform: "macOS", getHighEntropyValues: async () => ({ platform: "macOS", architecture: "arm", bitness: "64" }) });
    expect(await f.hintFacts()).toEqual({ os: "macos", arch: "arm", bits: 64 });
    expect(f.archClass("x86")).toBe("x86");
    expect(f.archClass("riscv")).toBe("other");
  });

  it("no client hints (Firefox / Safari): os from the UA, arch and bits omitted", async () => {
    const f = await load();
    setNav("userAgent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.1; rv:133.0) Gecko/20100101 Firefox/133.0");
    expect(f.browserMajor(navigator.userAgent)).toBe(133);
    expect(await f.hintFacts()).toEqual({ os: "macos", arch: undefined, bits: undefined });
  });

  it.each([
    [CHROME_UA, 131],
    ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/130.0.0.0", 130],
    ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15", 17],
    ["Mozilla/5.0 (X11; Linux x86_64) jsdom/26.0.0", undefined],
  ])("browserMajor %#", async (ua, want) => {
    expect((await load()).browserMajor(ua)).toBe(want);
  });

  it("missing connection / deviceMemory / getBattery / performance.memory / WebGL / IndexedDB → fields omitted, never zero", async () => {
    const f = await load();
    setNav("connection", undefined);
    setNav("deviceMemory", undefined);
    setNav("getBattery", undefined);
    setNav("hardwareConcurrency", undefined);
    vi.stubGlobal("indexedDB", undefined);
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    const sync = f.syncFacts();
    expect(sync).not.toHaveProperty("memGb", expect.anything());
    expect(sync.cores).toBeUndefined();
    expect(f.gpuRenderer()).toBeUndefined();
    await expect(f.idbRtt()).resolves.toBeUndefined();
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(1_000);
    const [row] = s.of("tab.machine");
    for (const k of ["gpu", "idbRttMs", "charging", "heapUsedMb", "heapLimitMb", "memGb", "cores"]) expect(row).not.toHaveProperty(k);
    expect(f.connectionFacts()).toEqual({});
    expect(f.throughput([])).toEqual({});
    expect(f.median([])).toBeUndefined();
  });

  it("connection type outside the enum → other", async () => {
    const f = await load();
    setNav("connection", { type: "bluetooth", effectiveType: "3g", downlink: 1.5, rtt: 300 });
    expect(f.connectionFacts()).toEqual({ type: "other", effectiveType: "3g", downlinkMbps: 1.5, rttMs: 300, saveData: undefined });
  });

  it("zero is unknown: downlink / rtt / deviceMemory of 0 → left out", async () => {
    const f = await load();
    setNav("connection", { type: "wifi", effectiveType: "4g", downlink: 0, rtt: 0 });
    setNav("deviceMemory", 0);
    expect(f.connectionFacts()).toEqual({ type: "wifi", effectiveType: "4g", downlinkMbps: undefined, rttMs: undefined });
    expect(f.syncFacts().memGb).toBeUndefined();
  });

  const res = (name: string, transferSize: number, responseStart: number, responseEnd: number) =>
    ({ name, transferSize, responseStart, responseEnd }) as unknown as PerformanceEntry;

  it("throughput: two overlapping 500 KB static downloads over 1 s read about 8000 kbps, not 4000", async () => {
    const f = await load();
    expect(f.throughput([res(`${STATIC}/a.js`, 500_000, 100, 1_000), res(`${STATIC}/b.js`, 500_000, 200, 1_100)]))
      .toEqual({ downKbps: 8000, probeBytes: 1_000_000 });
  });

  it("throughput: cached, cross-origin and non-static entries ignored; under 200 KB → downKbps left out", async () => {
    const f = await load();
    expect(f.throughput([
      res(`${STATIC}/a.js`, 150_000, 0, 100),
      res(`${STATIC}/cached.js`, 0, 0, 5),
      res(`${ORIGIN}/api/inbox`, 900_000, 0, 50),
      res("https://cdn.example.com/_next/static/chunks/x.js", 900_000, 0, 50),
    ])).toEqual({ downKbps: undefined, probeBytes: 150_000 });
    expect(f.throughput([res(`${STATIC}/cached.js`, 0, 0, 5)])).toEqual({});
  });

  it("bench is time-boxed: stops at ~30 ms and scales to the fixed work", async () => {
    const f = await load();
    let t = 0;
    vi.spyOn(performance, "now").mockImplementation(() => (t += 4));
    const ms = f.bench() as number;
    expect(t).toBeLessThanOrEqual(40);
    expect(ms).toBeGreaterThan(30 * 3_000_000 / (16_384 * 9));
  });
});

describe("connection, storage and CPU facts", () => {
  const fresh = { ...NAV_TIMING };
  const reused = { domainLookupStart: 3, domainLookupEnd: 3, connectStart: 3, secureConnectionStart: 0, connectEnd: 3, nextHopProtocol: "h3" };
  it.each([
    ["fresh https connection", fresh, { connectMs: 51.5, tlsMs: 26, dnsMs: 12.5, proto: "h2" }],
    ["plain http, h3 draft", { ...fresh, secureConnectionStart: 0, nextHopProtocol: "h3-29" }, { connectMs: 51.5, dnsMs: 12.5, proto: "h3" }],
    ["reused connection, cached DNS → only proto", reused, { proto: "h3" }],
    ["all zero (cross-origin redirect / prerender) → nothing", { domainLookupStart: 0, domainLookupEnd: 0, connectStart: 0, secureConnectionStart: 0, connectEnd: 0, nextHopProtocol: "" }, {}],
    ["unknown protocol → other", { ...reused, nextHopProtocol: "spdy/3" }, { proto: "other" }],
    ["API missing → nothing", undefined, {}],
  ])("navigation timing: %s", async (_, entry, want) => {
    expect((await load()).navTimingFacts(entry)).toEqual(want);
  });

  it.each([
    ["on", true, true],
    ["off", false, false],
    ["API missing", undefined, undefined],
  ])("saveData %s", async (_, saveData, want) => {
    const f = await load();
    setNav("connection", { type: "wifi", saveData });
    expect(f.connectionFacts().saveData).toBe(want);
  });

  it.each([
    ["present", { estimate: async () => ({ quota: 2 * GB, usage: 0.25 * GB }) }, { storageQuotaLeftMb: 1792 }],
    ["usage over quota → 0", { estimate: async () => ({ quota: GB, usage: 2 * GB }) }, { storageQuotaLeftMb: 0 }],
    ["quota 0 (unknown) → left out", { estimate: async () => ({ quota: 0, usage: 0 }) }, {}],
    ["estimate throws → left out", { estimate: async () => { throw new Error("x"); } }, {}],
    ["no estimate → left out", {}, {}],
    ["no navigator.storage → left out", undefined, {}],
  ])("storage: %s", async (_, storage, want) => {
    const f = await load();
    setNav("storage", storage);
    expect(await f.storageFacts()).toEqual(want);
  });

  it("CPU pressure: observed for the page's life; capture.stats carries worst + latest since the last row; tab.machine has none", async () => {
    stubMachine();
    const feed = pressureFeed();
    vi.stubGlobal("PressureObserver", feed.Ctor);
    const f = await load();
    stubProbes(f);
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(s.of("tab.machine")).toHaveLength(1);
    expect(s.of("tab.machine")[0]).not.toHaveProperty("cpuPressure");
    expect(f.chatterStats()).not.toHaveProperty("cpuPressure");
    await vi.advanceTimersByTimeAsync(120_000);
    feed.push("fair", "critical");
    feed.push("bogus", "nominal");
    expect(f.chatterStats()).toMatchObject({ cpuPressure: "critical", cpuPressureNow: "nominal" });
    expect(f.chatterStats()).toMatchObject({ cpuPressure: "nominal", cpuPressureNow: "nominal" });
    feed.push("serious");
    expect(f.chatterStats()).toMatchObject({ cpuPressure: "serious", cpuPressureNow: "serious" });
    expect(feed.made).toHaveBeenCalledTimes(1);
    expect(feed.disconnect).not.toHaveBeenCalled();
  });

  it.each([
    ["API missing", undefined],
    ["observe rejected", class { observe() { return Promise.reject(new DOMException("no", "NotSupportedError")); } disconnect() {} }],
    ["constructor throws", class { constructor() { throw new TypeError("x"); } }],
  ])("CPU pressure %s → left out, no error, tab.machine not held", async (_, ctor) => {
    stubMachine();
    vi.stubGlobal("PressureObserver", ctor);
    const f = await load();
    stubProbes(f);
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(s.of("tab.machine")).toHaveLength(1);
    const stats = f.chatterStats();
    for (const k of ["cpuPressure", "cpuPressureNow"]) expect(stats).not.toHaveProperty(k);
  });

  it.each([
    ["summed over every script in the frame", [10.04, 5, undefined], { layoutMs: 15 }],
    ["zero → left out", [0, 0], {}],
    ["API missing → left out", [undefined], {}],
  ])("forced layout in a long frame: %s", async (_, layouts, want) => {
    const entry = { scripts: layouts.map((l) => ({ duration: 60, sourceURL: "", invokerType: "classic-script", forcedStyleAndLayoutDuration: l })) } as unknown as PerformanceEntry;
    const out = (await load()).topScripts(entry);
    expect(out.layoutMs).toEqual((want as { layoutMs?: number }).layoutMs);
    if (!("layoutMs" in want)) expect(out).not.toHaveProperty("layoutMs");
  });

  it("browser without any of these APIs: tab.machine and net.probe go without the new fields, no error", async () => {
    stubMachine();
    setNav("storage", undefined);
    setNav("connection", undefined);
    vi.stubGlobal("fetch", okFetch());
    const f = await load();
    stubProbes(f);
    const s = spyDeps();
    const realByType = performance.getEntriesByType.bind(performance);
    vi.mocked(performance.getEntriesByType).mockImplementation((t) => (t === "navigation" ? [] : realByType(t)));
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(12_000);
    const [machine] = s.of("tab.machine");
    const [net] = s.of("net.probe");
    expect(machine).not.toHaveProperty("storageQuotaLeftMb");
    for (const k of ["connectMs", "tlsMs", "dnsMs", "proto", "saveData"]) expect(net).not.toHaveProperty(k);
  });
});

describe("shell", () => {
  it.each([
    ["desktop with hwAccel", { isDesktop: true, version: "1.2.3", hwAccel: false }, false, { shell: "desktop", shellVer: 10203, hwAccel: false }],
    ["desktop before ticket 19 (no hwAccel)", { isDesktop: true, version: "2.10.4" }, false, { shell: "desktop", shellVer: 21004, hwAccel: undefined }],
    ["desktop, unreadable version", { isDesktop: true, version: "unknown" }, false, { shell: "desktop", shellVer: undefined, hwAccel: undefined }],
    ["installed web app", undefined, true, { shell: "installed" }],
    ["browser tab", undefined, false, { shell: "tab" }],
  ])("%s", async (_, bridge, standalone, want) => {
    const f = await load();
    if (bridge) Object.defineProperty(window, "fasttShell", { configurable: true, value: bridge });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: standalone && q === "(display-mode: standalone)" }));
    expect(f.shellFacts()).toEqual(want);
  });

  it.each([["1.2.3", 10203], ["0.0.1", 1], ["12.0.99", 120099], ["1.100.0", undefined], ["v1", undefined], [undefined, undefined]])(
    "shellVer %j → %j", async (v, want) => {
      expect((await load()).shellVer(v)).toBe(want);
    });
});

describe("tab load rows", () => {
  it("one tab.machine + one net.probe (after first paint) per load; a second start (in-app navigation) adds none", async () => {
    stubMachine();
    vi.stubGlobal("fetch", okFetch());
    let painted = false;
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => setTimeout(() => { painted = true; cb(0); }, 16));
    const f = await load();
    stubProbes(f);
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    f.startChatterFacts(s.deps);
    expect(s.calls).toEqual([]);
    await vi.advanceTimersByTimeAsync(10);
    expect(painted).toBe(false);
    await vi.advanceTimersByTimeAsync(11_000);
    expect(painted).toBe(true);
    expect(s.calls.map((c) => c[1]).sort()).toEqual(["net.probe", "tab.machine"]);
    const [machine] = s.of("tab.machine");
    expect(machine).toEqual({
      browserMajor: 131, shell: "desktop", shellVer: 10203, hwAccel: false, cores: 8, memGb: 8, gpu: "nvidia", os: "windows",
      arch: "x86", bits: 64, screenW: 1920, screenH: 1080, dpr: 1.25, heapUsedMb: 120.5, heapLimitMb: 4096, charging: true,
      benchMs: 41.2, idbRttMs: 4.2, storageQuotaLeftMb: 19_968, deviceClass: "desktop",
    });
    expect(s.of("net.probe")).toEqual([{
      type: "wifi", effectiveType: "4g", downlinkMbps: 10, rttMs: 50, saveData: false, relayRttMs: 88.5, downKbps: 13_333, probeBytes: 250_000,
      connectMs: 51.5, tlsMs: 26, dnsMs: 12.5, proto: "h2",
    }]);
    const calls = vi.mocked(fetch).mock.calls;
    expect(calls.map(([u]) => String(u))).toEqual([0, 1, 2].map((i) => `${ORIGIN}/livez?rtt=${i}`));
    expect(calls.every(([, init]) => init?.credentials === undefined && init?.cache === "no-store")).toBe(true);
    await vi.advanceTimersByTimeAsync(60_000);
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(11_000);
    expect(s.calls).toHaveLength(2);
  });

  it("heapUsedMb is read when the row is built, not at start", async () => {
    stubMachine();
    const f = await load();
    stubProbes(f);
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    Object.defineProperty(performance, "memory", { configurable: true, value: { usedJSHeapSize: 300 * 1_048_576, jsHeapSizeLimit: 4096 * 1_048_576 } });
    await vi.advanceTimersByTimeAsync(1_000);
    expect(s.of("tab.machine")[0].heapUsedMb).toBe(300);
  });

  it("a throwing performance.memory still sends the tab.machine row, without heap", async () => {
    stubMachine();
    const f = await load();
    stubProbes(f);
    const s = spyDeps();
    Object.defineProperty(performance, "memory", { configurable: true, get: () => { throw new Error("blocked"); } });
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(1_000);
    const [row] = s.of("tab.machine");
    expect(row).toBeDefined();
    for (const k of ["heapUsedMb", "heapLimitMb"]) expect(row).not.toHaveProperty(k);
  });
});

describe("measuring a slow machine does not make it slower", () => {
  it("17 windows loading together: one benchmark, one WebGL read, one IndexedDB probe; all 17 rows carry the result", async () => {
    stubMachine();
    setNav("locks", fakeLocks());
    const runs = { bench: 0, gpu: 0, idb: 0 };
    const windows: ReturnType<typeof spyDeps>[] = [];
    for (let i = 0; i < 17; i++) {
      const f = await load();
      const p = stubProbes(f);
      p.bench.mockImplementation(() => { runs.bench += 1; return 41.2; });
      p.gpu.mockImplementation(() => { runs.gpu += 1; return RENDERER; });
      p.idb.mockImplementation(async () => { runs.idb += 1; return 4.2; });
      const s = spyDeps();
      f.startChatterFacts(s.deps);
      windows.push(s);
    }
    await vi.advanceTimersByTimeAsync(5_000);
    expect(runs).toEqual({ bench: 1, gpu: 1, idb: 1 });
    for (const w of windows) expect(w.of("tab.machine")).toEqual([expect.objectContaining({ benchMs: 41.2, gpu: "nvidia", idbRttMs: 4.2 })]);
    const shared = localStorage.getItem("oi-machine") ?? "";
    expect(JSON.parse(shared)).toEqual({ at: expect.any(Number), benchMs: 41.2, gpu: "nvidia", idbRttMs: 4.2 });
    expect(shared).not.toMatch(/GeForce|ANGLE/);
  });

  it("a result shared by another window is reused for 10 min, then measured again", async () => {
    stubMachine();
    localStorage.setItem("oi-machine", JSON.stringify({ at: T0 - 9 * 60_000, benchMs: 77, gpu: "intel", idbRttMs: 2 }));
    let f = await load();
    let p = stubProbes(f);
    let s = spyDeps();
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(p.bench).not.toHaveBeenCalled();
    expect(s.of("tab.machine")[0]).toMatchObject({ benchMs: 77, gpu: "intel", idbRttMs: 2 });
    await vi.advanceTimersByTimeAsync(60_000);
    f = await load();
    p = stubProbes(f);
    s = spyDeps();
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(p.bench).toHaveBeenCalledTimes(1);
    expect(s.of("tab.machine")[0]).toMatchObject({ benchMs: 41.2, gpu: "nvidia" });
  });

  it("input in the last 5 s postpones the benchmark; benchmark and WebGL read run in separate idle callbacks", async () => {
    stubMachine();
    const idle: (() => void)[] = [];
    vi.stubGlobal("requestIdleCallback", (cb: IdleRequestCallback) => setTimeout(() => {
      idle.push(() => undefined);
      cb({ didTimeout: false, timeRemaining: () => 50 });
    }, 0));
    const f = await load();
    const p = stubProbes(f);
    const order: string[] = [];
    p.bench.mockImplementation(() => { order.push(`bench@${idle.length}`); return 41.2; });
    p.gpu.mockImplementation(() => { order.push(`gpu@${idle.length}`); return RENDERER; });
    f.startChatterFacts(spyDeps().deps);
    window.dispatchEvent(new KeyboardEvent("keydown"));
    await vi.advanceTimersByTimeAsync(4_000);
    expect(p.bench).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(order).toHaveLength(2);
    const [b, g] = order.map((o) => Number(o.split("@")[1]));
    expect(g).toBeGreaterThan(b);
  });

  it("GPU probe: nothing is queued before first paint, and it runs only from its own idle callback", async () => {
    stubMachine();
    const paints: FrameRequestCallback[] = [];
    const idle: IdleRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => paints.push(cb));
    vi.stubGlobal("requestIdleCallback", (cb: IdleRequestCallback) => idle.push(cb));
    const f = await load();
    const p = stubProbes(f);
    f.startChatterFacts(spyDeps().deps);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(idle).toEqual([]);
    for (const cb of paints.splice(0)) cb(0);
    await vi.advanceTimersByTimeAsync(100);
    const runIdle = async () => { for (const cb of idle.splice(0)) cb({ didTimeout: false, timeRemaining: () => 50 }); await vi.advanceTimersByTimeAsync(0); };
    expect(p.gpu).not.toHaveBeenCalled();
    await runIdle();
    expect(p.bench).toHaveBeenCalledTimes(1);
    expect(p.gpu).not.toHaveBeenCalled();
    await runIdle();
    expect(p.gpu).toHaveBeenCalledTimes(1);
  });

  it("no requestIdleCallback (Safari): waits 5 s after load instead of running at once", async () => {
    stubMachine();
    vi.stubGlobal("requestIdleCallback", undefined);
    const f = await load();
    const p = stubProbes(f);
    f.startChatterFacts(spyDeps().deps);
    await vi.advanceTimersByTimeAsync(4_900);
    expect(p.bench).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(200);
    expect(p.bench).toHaveBeenCalledTimes(1);
  });

  it("an idle callback with too little time left postpones it", async () => {
    stubMachine();
    let left = 10;
    vi.stubGlobal("requestIdleCallback", (cb: IdleRequestCallback) => setTimeout(() => cb({ didTimeout: false, timeRemaining: () => left }), 0));
    const f = await load();
    const p = stubProbes(f);
    f.startChatterFacts(spyDeps().deps);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(p.bench).not.toHaveBeenCalled();
    left = 50;
    await vi.advanceTimersByTimeAsync(1_100);
    expect(p.bench).toHaveBeenCalledTimes(1);
  });

  it("a hidden window postpones it; tab.machine still goes by 60 s without the unmeasured fields, and nothing runs after", async () => {
    stubMachine();
    visibility = "hidden";
    const f = await load();
    const p = stubProbes(f);
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(59_000);
    expect(p.bench).not.toHaveBeenCalled();
    expect(s.of("tab.machine")).toEqual([]);
    await vi.advanceTimersByTimeAsync(1_000);
    const [row] = s.of("tab.machine");
    expect(row).toMatchObject({ browserMajor: 131, os: "windows", charging: true });
    for (const k of ["benchMs", "gpu", "idbRttMs"]) expect(row).not.toHaveProperty(k);
    visibility = "visible";
    await vi.advanceTimersByTimeAsync(10_000);
    expect(p.bench).not.toHaveBeenCalled();
    expect(p.gpu).not.toHaveBeenCalled();
    expect(s.of("tab.machine")).toHaveLength(1);
  });

  it("hidden, then visible: runs after it comes back", async () => {
    stubMachine();
    visibility = "hidden";
    const f = await load();
    const p = stubProbes(f);
    f.startChatterFacts(spyDeps().deps);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(p.bench).not.toHaveBeenCalled();
    visibility = "visible";
    await vi.advanceTimersByTimeAsync(1_100);
    expect(p.bench).toHaveBeenCalledTimes(1);
  });

  it("pagehide before the 60 s machine deadline still flushes sync+hint tab.machine facts once", async () => {
    stubMachine();
    visibility = "hidden";
    const f = await load();
    stubProbes(f);
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(s.of("tab.machine")).toEqual([]);
    for (const fn of s.unload) fn();
    expect(s.of("tab.machine")).toHaveLength(1);
    expect(s.of("tab.machine")[0]).toMatchObject({ cores: 8, memGb: 8, os: "windows", deviceClass: "desktop" });
    await vi.advanceTimersByTimeAsync(65_000);
    expect(s.of("tab.machine")).toHaveLength(1);
  });

  it("deviceClass classifies mobile, tablet and desktop", async () => {
    const f = await load();
    expect(f.deviceClass("ios", 390)).toBe("mobile");
    expect(f.deviceClass("ios", 820)).toBe("tablet");
    expect(f.deviceClass("windows", 1920)).toBe("desktop");
    expect(f.deviceClass("macos", 640)).toBe("mobile");
  });

  it("topScripts extracts renderMs, styleMs and hadInput even when scripts array is empty", async () => {
    const f = await load();
    const out = f.topScripts({
      startTime: 100, duration: 180, renderStart: 200, styleAndLayoutStart: 230, firstUIEventTimestamp: 95, scripts: [],
    } as unknown as PerformanceEntry);
    expect(out).toEqual({ renderMs: 80, styleMs: 50, hadInput: true });
  });

  it("WebGL context is released even when the renderer read throws", async () => {
    const f = await load();
    const loseContext = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      getExtension: (n: string) => (n === "WEBGL_lose_context" ? { loseContext } : null),
      getParameter: () => { throw new Error("lost"); },
    } as never);
    expect(f.gpuRenderer()).toBeUndefined();
    expect(loseContext).toHaveBeenCalledTimes(1);
  });

  it("10× slower clock: no synchronous block from this module reaches 50 ms, benchMs still measured", { retry: 2 }, async () => {
    vi.useRealTimers();
    const real = performance.now.bind(performance);
    const base = real();
    vi.spyOn(performance, "now").mockImplementation(() => base + (real() - base) * 10);
    const blocks: number[] = [];
    vi.stubGlobal("requestIdleCallback", (cb: IdleRequestCallback) => setTimeout(() => {
      const t0 = performance.now();
      cb({ didTimeout: false, timeRemaining: () => 50 });
      blocks.push(performance.now() - t0);
    }, 0));
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => setTimeout(() => cb(0), 0));
    vi.stubGlobal("indexedDB", fakeIdb());
    const f = await load();
    const s = spyDeps();
    const t0 = performance.now();
    f.startChatterFacts(s.deps);
    blocks.push(performance.now() - t0);
    await vi.waitFor(() => expect(s.of("tab.machine")).toHaveLength(1), { timeout: 5_000 });
    expect(blocks.length).toBeGreaterThanOrEqual(3);
    expect(Math.max(...blocks)).toBeLessThan(50);
    expect(s.of("tab.machine")[0].benchMs).toBeGreaterThan(0);
  });
});

describe("every probe has a deadline; machine and net rows do not wait for each other", () => {
  it("IndexedDB open that never answers → left out after 2 s; onblocked counts as timed out", async () => {
    const f = await load();
    vi.stubGlobal("indexedDB", { open: () => ({}) });
    let got: unknown = "pending";
    void f.idbRtt().then((v) => { got = v; });
    await vi.advanceTimersByTimeAsync(1_999);
    expect(got).toBe("pending");
    await vi.advanceTimersByTimeAsync(1);
    expect(got).toBeUndefined();
    vi.stubGlobal("indexedDB", { open: () => { const req: Record<string, unknown> = {}; setTimeout(() => (req.onblocked as () => void)(), 0); return req; } });
    const blocked = f.idbRtt();
    await vi.advanceTimersByTimeAsync(1);
    await expect(blocked).resolves.toBeUndefined();
  });

  it("/livez that never answers: 3 s per request, relayRttMs left out, net.probe still goes; tab.machine did not wait", async () => {
    stubMachine();
    vi.stubGlobal("fetch", vi.fn((_u: string, init?: RequestInit) => new Promise((_, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
    })));
    const f = await load();
    stubProbes(f);
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(s.of("tab.machine")).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(7_900);
    expect(s.of("net.probe")).toEqual([]);
    await vi.advanceTimersByTimeAsync(200);
    expect(s.of("net.probe")).toEqual([{ type: "wifi", effectiveType: "4g", downlinkMbps: 10, rttMs: 50, saveData: false, downKbps: 13_333, probeBytes: 250_000, connectMs: 51.5, tlsMs: 26, dnsMs: 12.5, proto: "h2" }]);
  });

  it("machine probes stuck (hidden window) → net.probe still goes", async () => {
    stubMachine();
    vi.stubGlobal("fetch", okFetch());
    visibility = "hidden";
    const f = await load();
    stubProbes(f);
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    await vi.advanceTimersByTimeAsync(11_000);
    expect(s.of("tab.machine")).toEqual([]);
    expect(s.of("net.probe")).toHaveLength(1);
  });
});

describe("relay RTT is the round trip on a reused connection", () => {
  const entry = (connect: number, rtt: number) => ({ connectStart: 5, connectEnd: 5 + connect, requestStart: 10, responseStart: 10 + rtt });

  async function rttWith(byIndex: (i: number) => object | undefined, ok = true) {
    const f = await load();
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok, status: ok ? 200 : 503, text: async () => "" })));
    vi.spyOn(performance, "getEntriesByName").mockImplementation((name) => {
      const e = byIndex(Number(new URL(name).searchParams.get("rtt")));
      return (e ? [e] : []) as unknown as PerformanceEntryList;
    });
    const rtt = f.relayRtt();
    await vi.advanceTimersByTimeAsync(5_000);
    return rtt;
  }

  it("a sample that paid a handshake is dropped; median of the reused ones", async () => {
    expect(await rttWith((i) => [entry(25, 140), entry(0, 80), entry(0, 90)][i])).toBe(85);
  });

  it("no entry (buffer full) is dropped; fewer than 2 usable samples → left out", async () => {
    expect(await rttWith((i) => [entry(25, 140), undefined, entry(0, 90)][i])).toBeUndefined();
  });

  it("a non-ok answer is not a sample", async () => {
    expect(await rttWith(() => entry(0, 3), false)).toBeUndefined();
  });

  it("timing buffer full: the entry an observer delivers after the response still counts", async () => {
    const f = await load();
    const rtts = [80, 90, 100];
    vi.stubGlobal("PerformanceObserver", class {
      constructor(private cb: (l: { getEntriesByName: (n: string) => object[] }) => void) {}
      observe() {
        const own = (name: string) => rtts[Number(new URL(name).searchParams.get("rtt"))];
        const deliver = (name: string) => this.cb({ getEntriesByName: (n) => (n === name ? [{ name, ...entry(0, own(name)) }] : []) });
        vi.mocked(fetch).mockImplementationOnce(async (u) => {
          setTimeout(() => deliver(String(u)), 300);
          return { ok: true, status: 200, text: async () => "" } as Response;
        });
      }
      disconnect() {}
    });
    vi.stubGlobal("fetch", vi.fn());
    vi.spyOn(performance, "getEntriesByName").mockReturnValue([]);
    const rtt = f.relayRtt();
    await vi.advanceTimersByTimeAsync(5_000);
    expect(await rtt).toBe(90);
  });
});

describe("net.sse counts reconnect episodes", () => {
  const fire = (es: EventTarget, type: string) => es.dispatchEvent(new Event(type));

  async function sse() {
    const f = await load();
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    const pagehide = () => { for (const fn of s.unload) fn(); return s.of("net.sse").map((m) => m.reconnects); };
    return { f, s, pagehide };
  }

  it("first open is not counted; the browser's own reconnect on the same socket is one episode", async () => {
    const { f, pagehide } = await sse();
    const stream = {};
    const es = new EventTarget();
    f.watchSse(stream, es);
    fire(es, "open");
    expect(pagehide()).toEqual([]);
    fire(es, "error");
    fire(es, "open");
    expect(pagehide()).toEqual([1]);
  });

  it("failed attempts are not counted: lost, two failed retries, then open → one episode; never opened → none", async () => {
    const { f, pagehide } = await sse();
    const stream = {};
    let es = new EventTarget();
    f.watchSse(stream, es);
    fire(es, "open");
    fire(es, "error");
    for (let i = 0; i < 2; i++) {
      es = new EventTarget();
      f.watchSse(stream, es);
      fire(es, "error");
    }
    const never = {};
    for (let i = 0; i < 3; i++) {
      const e = new EventTarget();
      f.watchSse(never, e);
      fire(e, "error");
    }
    expect(pagehide()).toEqual([]);
    es = new EventTarget();
    f.watchSse(stream, es);
    fire(es, "open");
    expect(pagehide()).toEqual([1]);
  });

  it("a reopen the app asked for (idle pause, scope switch, pass renew) is not counted", async () => {
    const { f, pagehide } = await sse();
    const stream = {};
    for (let i = 0; i < 3; i++) {
      const es = new EventTarget();
      f.watchSse(stream, es);
      fire(es, "open");
    }
    expect(pagehide()).toEqual([]);
  });

  it("4 Cells reopening within 10 s are one episode; another 11 s later is a second", async () => {
    const { f, pagehide } = await sse();
    const drop = () => {
      const s = {};
      const es = new EventTarget();
      f.watchSse(s, es);
      fire(es, "open");
      fire(es, "error");
      return es;
    };
    const cells = [drop(), drop(), drop(), drop()];
    for (const es of cells) {
      fire(es, "open");
      await vi.advanceTimersByTimeAsync(2_000);
    }
    await vi.advanceTimersByTimeAsync(11_000);
    fire(drop(), "open");
    expect(pagehide()).toEqual([2]);
  });

  it("emits hourly (zero included); at pagehide only with reconnects to report", async () => {
    const { s, pagehide } = await sse();
    await vi.advanceTimersByTimeAsync(3_600_000);
    expect(s.of("net.sse")).toEqual([{ reconnects: 0, windowS: 3600 }]);
    expect(pagehide()).toEqual([0]);
  });

  async function wiredBus() {
    class ES extends EventTarget {
      static all: ES[] = [];
      readyState = 1;
      onopen: (() => void) | null = null;
      onerror: (() => void) | null = null;
      onmessage: (() => void) | null = null;
      constructor(public url: string) { super(); ES.all.push(this); }
      close() { this.readyState = 2; }
      fire(type: "open" | "error") {
        if (type === "error") this.readyState = 2;
        this.dispatchEvent(new Event(type));
        (type === "open" ? this.onopen : this.onerror)?.();
      }
    }
    vi.stubGlobal("EventSource", ES);
    vi.resetModules();
    const { eventBus } = await import("./events");
    const f = await import("./chatterFacts");
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    eventBus.on("toasts", () => {});
    eventBus.setScope("all");
    await vi.advanceTimersByTimeAsync(50);
    const reconnects = () => { for (const fn of s.unload) fn(); return s.of("net.sse").map((m) => m.reconnects); };
    return { ES, eventBus, reconnects };
  }

  it("wired to the real event stream: lost + failed retry + reopen = 1; app idle/wake adds none", async () => {
    const { ES, eventBus, reconnects } = await wiredBus();
    ES.all.at(-1)!.fire("open");
    ES.all.at(-1)!.fire("error");
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS);
    ES.all.at(-1)!.fire("error");
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS * 2);
    ES.all.at(-1)!.fire("open");
    expect(ES.all.length).toBeGreaterThanOrEqual(3);
    await vi.advanceTimersByTimeAsync(20_000);
    eventBus.idle(true);
    eventBus.idle(false);
    await vi.advanceTimersByTimeAsync(50);
    ES.all.at(-1)!.fire("open");
    expect(reconnects()).toEqual([1]);
  });

  it("a stream silent for 45 s that the watchdog reopens is one episode", async () => {
    const { ES, reconnects } = await wiredBus();
    ES.all.at(-1)!.fire("open");
    const before = ES.all.length;
    await vi.advanceTimersByTimeAsync(STALE_MS + 2 * TICK_MS);
    expect(ES.all.length).toBe(before + 1);
    ES.all.at(-1)!.fire("open");
    expect(reconnects()).toEqual([1]);
  });
});

describe("capture.stats additions, frame scripts, cache.persist", () => {
  it("timerLateMs: max lateness of visible ticks, hidden ticks ignored, reset on each stats row", async () => {
    const f = await load();
    f.noteTick(T0, true, 10_000);
    f.noteTick(T0 + 14_000, true, 10_000);
    f.noteTick(T0 + 24_500, true, 10_000);
    expect(f.chatterStats().timerLateMs).toBe(4000);
    expect(f.chatterStats().timerLateMs).toBeUndefined();
    f.noteTick(T0 + 60_000, false, 10_000);
    f.noteTick(T0 + 90_000, true, 10_000);
    expect(f.chatterStats().timerLateMs).toBeUndefined();
    f.noteTick(T0 + 99_000, true, 10_000);
    expect(f.chatterStats().timerLateMs).toBe(0);
  });

  it("timerLateMs: a hide between two visible ticks (throttled timer) is not lateness", async () => {
    const f = await load();
    f.startChatterFacts(spyDeps().deps);
    let state: DocumentVisibilityState = "visible";
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
    f.noteTick(T0, true, 10_000);
    state = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    state = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    f.noteTick(T0 + 60_000, true, 10_000);
    expect(f.chatterStats().timerLateMs).toBeUndefined();
    f.noteTick(T0 + 71_000, true, 10_000);
    expect(f.chatterStats().timerLateMs).toBe(1000);
  });

  it("docsOpen: each document holds one oi-doc lock; 3 held → 3, other locks not counted, queried at most once per 60 s", async () => {
    const held = [{ name: "oi-doc:a" }, { name: "oi-doc:b" }, { name: "other" }];
    const query = vi.fn(async () => ({ held }));
    const request = vi.fn((name: string, a: unknown, _b?: unknown) => {
      if (!name.startsWith("oi-doc:")) return new Promise<void>(() => {});
      held.push({ name });
      void (a as () => Promise<void>)();
      return new Promise<void>(() => {});
    });
    setNav("locks", { request, query });
    const f = await load();
    f.startChatterFacts(spyDeps().deps);
    await vi.advanceTimersByTimeAsync(0);
    const docLocks = request.mock.calls.filter(([n]) => n.startsWith("oi-doc:"));
    expect(docLocks).toHaveLength(1);
    expect(docLocks[0][0]).toMatch(/^oi-doc:[0-9a-f-]{36}$/);
    expect(f.chatterStats().docsOpen).toBe(3);
    expect(query).toHaveBeenCalledTimes(1);
    held.pop();
    await vi.advanceTimersByTimeAsync(30_000);
    f.chatterStats();
    expect(query).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(30_000);
    f.chatterStats();
    await vi.advanceTimersByTimeAsync(0);
    expect(query).toHaveBeenCalledTimes(2);
    expect(f.chatterStats().docsOpen).toBe(2);
  });

  it("no Web Locks → docsOpen omitted", async () => {
    setNav("locks", undefined);
    const f = await load();
    f.startChatterFacts(spyDeps().deps);
    expect(f.chatterStats()).not.toHaveProperty("docsOpen");
  });

  it("LoAF: top 3 by duration; only same-origin .js files are named, everything else is one class word with no function name", async () => {
    const f = await load();
    const entry = {
      scripts: [
        { duration: 5, sourceURL: `${STATIC}/a.js`, sourceFunctionName: "a", invokerType: "user-callback" },
        { duration: 80.04, sourceURL: `${STATIC}/main-app-12ab.js?v=3#x`, sourceFunctionName: "flushSync", invokerType: "event-listener" },
        { duration: 30, sourceURL: "https://fans.example.com/u/12345.js", sourceFunctionName: "fanName", invokerType: "classic-script" },
        { duration: 55, sourceURL: "/_next/static/chunks/page-9f.mjs#top", sourceFunctionName: "", invokerType: "weird" },
        { duration: 1, sourceURL: "x.js", sourceFunctionName: "z", invokerType: "module-script" },
      ],
    } as unknown as PerformanceEntry;
    expect(f.topScripts(entry)).toEqual({
      s1File: "main-app-12ab.js", s1Fn: "flushSync", s1Inv: "event-listener", s1Ms: 80,
      s2File: "page-9f.mjs", s2Fn: undefined, s2Inv: "other", s2Ms: 55,
      s3File: "external.js", s3Fn: undefined, s3Inv: "classic-script", s3Ms: 30,
    });
    expect(f.topScripts({} as PerformanceEntry)).toEqual({});
  });

  it.each([
    ["extension", "chrome-extension://abcdef/PrivateExtension.js", "external.js", undefined],
    ["blob", `blob:${ORIGIN}/0b1c2d3e-aaaa-bbbb-cccc-123456789abc`, "external.js", undefined],
    ["data", "data:text/javascript,alert(1)", "external.js", undefined],
    ["inline (page URL)", `${ORIGIN}/messages-pro/7/fan_handle`, "inline.js", "inv_on_click"],
    ["no URL", "", "anonymous.js", "inv_on_click"],
  ])("LoAF script from %s → %s without leaking sourceFunctionName", async (_, sourceURL, wantFile, wantFn) => {
    const f = await load();
    const entry = { scripts: [{ duration: 60, sourceURL, sourceFunctionName: "someFanHandle", invoker: "BUTTON#fan_secret.onclick", invokerType: "classic-script" }] } as unknown as PerformanceEntry;
    expect(f.topScripts(entry)).toEqual({ s1File: wantFile, s1Fn: wantFn, s1Inv: "classic-script", s1Ms: 60 });
  });

  it("LoAF normalizes bound/async/method fn names and falls back to allowlisted invoker tokens with zero PII", async () => {
    const f = await load();
    const entry = {
      scripts: [
        { duration: 90, sourceURL: `${STATIC}/a.js`, sourceFunctionName: "bound dispatchEvent", invoker: "DIV#secret.onclick", invokerType: "event-listener" },
        { duration: 70, sourceURL: `${STATIC}/b.js`, sourceFunctionName: "", invoker: "TimerHandler:setTimeout", invokerType: "user-callback" },
        { duration: 50, sourceURL: "", sourceFunctionName: "secretFanName", invoker: "FrameRequestCallback", invokerType: "user-callback" },
      ],
    } as unknown as PerformanceEntry;
    expect(f.topScripts(entry)).toEqual({
      s1File: "a.js", s1Fn: "dispatchEvent", s1Inv: "event-listener", s1Ms: 90,
      s2File: "b.js", s2Fn: "inv_setTimeout", s2Inv: "user-callback", s2Ms: 70,
      s3File: "anonymous.js", s3Fn: "inv_rAF", s3Inv: "user-callback", s3Ms: 50,
    });
    expect(f.invokerToken("DIV#Sentinel_Q7.onpointerdown")).toBe("inv_on_pointerdown");
    expect(f.invokerToken("Window.onstorage")).toBe("inv_Window_storage");
    expect(f.invokerToken("MessagePort.onmessage")).toBe("inv_MessagePort");
    expect(f.invokerToken("EventSource.onmessage")).toBe("inv_EventSource");
    expect(f.invokerToken("CustomThing#Sentinel_Q7.onweird")).toBeUndefined();
  });

  it("cache.persist: at most once per 5 min, at once when a write took > 50 ms; nothing before start", async () => {
    const f = await load();
    const s = spyDeps();
    const persist = (queries: number, ms: number) => {
      let t = 0;
      const now = vi.spyOn(performance, "now").mockImplementation(() => t);
      f.persistBody({ clientState: { queries: Array(queries).fill(0) } });
      t = ms;
      f.notePersisted();
      now.mockRestore();
    };
    persist(1, 3);
    f.startChatterFacts(s.deps);
    persist(42, 18.54);
    persist(43, 20);
    await vi.advanceTimersByTimeAsync(120_000);
    persist(44, 72.25);
    await vi.advanceTimersByTimeAsync(170_000);
    persist(45, 10);
    await vi.advanceTimersByTimeAsync(10_000);
    persist(46, 10);
    expect(s.of("cache.persist").map((m) => [m.queries, m.writeMs])).toEqual([[42, 18.5], [44, 72.3], [46, 10]]);
    expect(s.of("cache.persist")[0].bytes).toBe(JSON.stringify({ clientState: { queries: Array(42).fill(0) } }).length);
  });

  it("persistClient: an unserializable snapshot (BigInt) settles without rejecting and logs no cache.persist", async () => {
    vi.stubGlobal("indexedDB", fakeIdb());
    const f = await load();
    const { createIdbPersister } = await import("./rqPersister");
    const s = spyDeps();
    f.startChatterFacts(s.deps);
    const p = createIdbPersister();
    const bad = p.persistClient({ timestamp: 1, buster: "", clientState: { queries: [{ state: { data: 1n } }], mutations: [] } } as never);
    await vi.advanceTimersByTimeAsync(10);
    await expect(bad).resolves.toBeUndefined();
    expect(s.of("cache.persist")).toEqual([]);
    const good = p.persistClient({ timestamp: 1, buster: "", clientState: { queries: [{ state: { data: 1 } }], mutations: [] } } as never);
    await vi.advanceTimersByTimeAsync(10);
    await good;
    expect(s.of("cache.persist")).toEqual([{ bytes: expect.any(Number), queries: 1, writeMs: expect.any(Number) }]);
  });
});

describe("real client → relay ingest path", () => {
  type Ev = { v?: number; kind: string; opId: string; ts: number; seq?: number; meta?: Record<string, unknown> };
  type Body = { docId?: string; events: Ev[] };

  it("importing perfLog starts nothing; perfBoot() starts the facts, once", async () => {
    stubMachine();
    const locks = fakeLocks();
    setNav("locks", locks);
    vi.stubGlobal("fetch", okFetch());
    vi.resetModules();
    vi.doMock("./perfOutbox", async (orig) => ({ ...(await orig<typeof import("./perfOutbox")>()), idbStore: () => memoryStore() }));
    await import("./perfV2Runtime");
    await (await import("./chatterFacts")).chatterFactsProbesMod.preload();
    const perf = await import("./perfLog");
    const probes = stubProbes(await import("./chatterFacts"));
    const ours = () => locks.request.mock.calls.map(([n]) => String(n)).filter((n) => n.startsWith("oi-"));
    const livez = () => vi.mocked(fetch).mock.calls.filter(([u]) => String(u).includes("/livez")).length;
    await vi.advanceTimersByTimeAsync(60_000);
    vi.doUnmock("./perfOutbox");
    expect(ours()).toEqual([]);
    expect(fetch).not.toHaveBeenCalled();
    expect(probes.bench).not.toHaveBeenCalled();
    perf.perfBoot();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(ours().filter((n) => n.startsWith("oi-doc:"))).toHaveLength(1);
    expect(probes.bench).toHaveBeenCalledTimes(1);
    const probed = livez();
    expect(probed).toBeGreaterThan(0);
    perf.perfBoot();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(ours().filter((n) => n.startsWith("oi-doc:"))).toHaveLength(1);
    expect(livez()).toBe(probed);
  });

  it("tab.machine, net.probe, a LoAF frame and CPU pressure leave through the v2 outbox (not LEGACY_DROPS), dated by this document's load", async () => {
    stubMachine();
    const feed = pressureFeed();
    vi.stubGlobal("PressureObserver", feed.Ctor);
    const loaf: { cb?: (l: { getEntries: () => object[] }) => void } = {};
    const RealPO = PerformanceObserver;
    vi.stubGlobal("PerformanceObserver", class extends RealPO {
      static supportedEntryTypes = [...(RealPO.supportedEntryTypes ?? []), "long-animation-frame"];
      constructor(cb: PerformanceObserverCallback) { super(cb); this.cb = cb; }
      cb: PerformanceObserverCallback;
      observe(o: PerformanceObserverInit) {
        if (o.type === "long-animation-frame") loaf.cb = this.cb as unknown as typeof loaf.cb;
        else super.observe(o);
      }
    });
    sessionStorage.setItem("chatterly:perf-tab-opened-at", String(T0 - 4 * 3_600_000));
    const posts: { url: string; body: Body }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.body) posts.push({ url, body: JSON.parse(String(init.body)) as Body });
      const n = init?.body ? (JSON.parse(String(init.body)) as Body).events.length : 0;
      return { ok: true, status: 200, headers: new Headers(), text: async () => "", json: async () => ({ ok: true, v: 2, accepted: n, dup: 0, rejected: 0, capture: true }) };
    }));
    vi.resetModules();
    vi.doMock("./perfOutbox", async (orig) => ({ ...(await orig<typeof import("./perfOutbox")>()), idbStore: () => memoryStore() }));
    await import("./perfV2Runtime");
    await (await import("./chatterFacts")).chatterFactsProbesMod.preload();
    const perf = await import("./perfLog");
    stubProbes(await import("./chatterFacts"));
    perf.perfBoot();
    const { setPerfIdentity } = await import("./perfIdentity");
    setPerfIdentity("chatter", "7");
    await vi.advanceTimersByTimeAsync(30_000);
    loaf.cb?.({ getEntries: () => [{ duration: 180, blockingDuration: 120, scripts: [
      { duration: 90, sourceURL: `${STATIC}/main-app.js`, sourceFunctionName: "flushSync", invokerType: "event-listener", forcedStyleAndLayoutDuration: 31.5 },
      { duration: 40, sourceURL: "chrome-extension://x/inject.js", invokerType: "classic-script", forcedStyleAndLayoutDuration: 2 },
    ] }] });
    feed.push("fair", "critical", "serious");
    vi.setSystemTime(Date.now() + 3_600_000);
    await vi.advanceTimersByTimeAsync(50_000);
    vi.doUnmock("./perfOutbox");

    const legacy = posts.filter((p) => !("docId" in p.body)).flatMap((p) => p.body.events.map((e) => e.kind));
    expect(legacy).not.toContain("tab.machine");
    const v2 = posts.filter((p) => "docId" in p.body).flatMap((p) => p.body.events);
    const facts = v2.filter((e) => e.kind === "tab.machine" || e.kind === "net.probe").sort((a, b) => b.kind.localeCompare(a.kind));
    expect(facts.map((e) => [e.kind, e.v])).toEqual([["tab.machine", 2], ["net.probe", 2]]);
    expect(facts[0].ts).toBeGreaterThanOrEqual(T0);
    expect(facts[0].meta).toMatchObject({ benchMs: 41.2, gpu: "nvidia", idbRttMs: 4.2 });
    expect(perf.perfTabContext().tabOpenedAt).toBe(T0 - 4 * 3_600_000);
    const stats = v2.filter((e) => e.kind === "capture.stats").at(-1);
    expect(stats?.meta).toMatchObject({ timerLateMs: 0, cpuPressure: "critical", cpuPressureNow: "serious" });
    const frame = v2.find((e) => e.kind === "frame");
    expect(frame?.meta).toMatchObject({ layoutMs: 33.5, s1File: "main-app.js", s2File: "external.js" });

    const golden = [...facts, frame!, stats!].map((e, i) => ({ ...e, opId: `${e.kind}:${i + 1}:a1`, ts: 1_765_000_000_000 + i, seq: i, meta: e.meta }));
    await expect(`${JSON.stringify(golden, null, 2)}\n`).toMatchFileSnapshot("./__fixtures__/perflog-chatter-facts.json");
  });

  it.each(["__perfObserversOff", "__perfLogNoIngest"])("%s: no probe, benchmark, lock or timer", async (flag) => {
    stubMachine();
    const feed = pressureFeed();
    vi.stubGlobal("PressureObserver", feed.Ctor);
    const locks = fakeLocks();
    setNav("locks", locks);
    vi.stubGlobal("fetch", okFetch());
    const fakeTimeout = globalThis.setTimeout;
    const fakeInterval = globalThis.setInterval;
    const delays: number[] = [];
    globalThis.setTimeout = ((fn: () => void, ms?: number) => (delays.push(ms ?? 0), fakeTimeout(fn, ms))) as typeof setTimeout;
    globalThis.setInterval = ((fn: () => void, ms?: number) => (delays.push(ms ?? 0), fakeInterval(fn, ms))) as typeof setInterval;
    Object.assign(window, { [flag]: true });
    try {
      vi.resetModules();
      vi.doMock("./perfOutbox", async (orig) => ({ ...(await orig<typeof import("./perfOutbox")>()), idbStore: () => memoryStore() }));
      await import("./perfV2Runtime");
      await (await import("./chatterFacts")).chatterFactsProbesMod.preload();
      const perf = await import("./perfLog");
      const p = stubProbes(await import("./chatterFacts"));
      perf.perfBoot();
      await vi.advanceTimersByTimeAsync(120_000);
      vi.doUnmock("./perfOutbox");
      expect(p.bench).not.toHaveBeenCalled();
      expect(p.gpu).not.toHaveBeenCalled();
      expect(p.idb).not.toHaveBeenCalled();
      expect(feed.made).not.toHaveBeenCalled();
      expect(locks.request.mock.calls.filter(([n]) => n.startsWith("oi-"))).toEqual([]);
      expect(vi.mocked(fetch).mock.calls.filter(([u]) => String(u).includes("/livez"))).toEqual([]);
      expect(delays.filter((ms) => [60_000, 2_000, 3_600_000].includes(ms))).toEqual([]);
    } finally {
      globalThis.setTimeout = fakeTimeout;
      globalThis.setInterval = fakeInterval;
      Reflect.deleteProperty(window, flag);
    }
  });
});
