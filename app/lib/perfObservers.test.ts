import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";

import { perfMeta } from "./perfKinds";
import { createObservers, inputName, rollingCap } from "./perfObservers";
import { memoryStore } from "./perfOutbox";

type Cb = (list: { getEntries: () => object[] }) => void;

function fakePO(types: string[]) {
  const made: { type: string; cb: Cb; disconnect: ReturnType<typeof vi.fn> }[] = [];
  class FakeObserver {
    static supportedEntryTypes = types;
    cb: Cb;
    disconnect = vi.fn();
    constructor(cb: Cb) { this.cb = cb; }
    observe(o: { type: string }) { made.push({ type: o.type, cb: this.cb, disconnect: this.disconnect }); }
  }
  vi.stubGlobal("PerformanceObserver", FakeObserver);
  const deliver = (type: string, entries: object[]) => made.find((m) => m.type === type)!.cb({ getEntries: () => entries });
  return { made, deliver };
}

const started: ReturnType<typeof createObservers>[] = [];

function setup(clock: () => number = () => 0, extra: Partial<Parameters<typeof createObservers>[0]> = {}) {
  const out: [string, Record<string, unknown>][] = [];
  const obs = createObservers({ sink: (kind, meta) => out.push([kind, meta]), fgNow: () => 60_000, now: () => 1, clock, ...extra });
  started.push(obs);
  return { obs, out };
}

afterEach(() => {
  for (const o of started.splice(0)) o.stop();
  vi.doUnmock("./perfOutbox");
  vi.doUnmock("./perfKinds.json");
  Reflect.deleteProperty(document, "visibilityState");
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  sessionStorage.clear();
  localStorage.clear();
  document.body.innerHTML = "";
});

describe("perfObservers", () => {
  it("emit does no stringify and no DOM read; names resolve at idle flush", () => {
    const po = fakePO(["event", "long-animation-frame"]);
    const { obs, out } = setup();
    obs.start();
    document.body.innerHTML = '<div data-track="send"><span id="s">secret text</span></div><button id="b">secret</button>';
    const s = document.getElementById("s")!;
    const b = document.getElementById("b")!;
    const stringify = vi.spyOn(JSON, "stringify");
    const getAttr = vi.spyOn(Element.prototype, "getAttribute");
    const closest = vi.spyOn(Element.prototype, "closest");
    po.deliver("event", [
      { duration: 250, interactionId: 1, target: s },
      { duration: 150, interactionId: 2, target: b },
      { duration: 300, interactionId: 3, target: b },
    ]);
    po.deliver("long-animation-frame", [{ duration: 120, blockingDuration: 70 }, { duration: 60, blockingDuration: 20 }]);
    expect(stringify).not.toHaveBeenCalled();
    expect(getAttr).not.toHaveBeenCalled();
    expect(closest).not.toHaveBeenCalled();
    expect(out).toEqual([]);
    obs.flush();
    expect(out).toEqual([
      ["input", { name: "send", durationMs: 250 }],
      ["input", { name: "role:button", durationMs: 300 }],
      ["frame", { blockingMs: 70, durationMs: 120 }],
    ]);
    expect(JSON.stringify(out)).not.toContain("secret");
  });

  it("input names a chat button by its data-track", () => {
    const po = fakePO(["event"]);
    const { obs, out } = setup();
    obs.start();
    document.body.innerHTML = '<button data-track="script-step"><span id="s">secret</span></button>';
    po.deliver("event", [{ duration: 250, interactionId: 1, target: document.getElementById("s") }]);
    obs.flush();
    expect(out).toEqual([["input", { name: "script-step", durationMs: 250 }]]);
  });

  it("flush runs in requestIdleCallback with a 2 s timeout", () => {
    const po = fakePO(["event"]);
    const ric = vi.fn((_cb: () => void, _o: { timeout: number }) => 1);
    vi.stubGlobal("requestIdleCallback", ric);
    vi.stubGlobal("cancelIdleCallback", vi.fn());
    const { obs, out } = setup();
    obs.start();
    po.deliver("event", [{ duration: 250, interactionId: 1, target: null }]);
    po.deliver("event", [{ duration: 250, interactionId: 2, target: null }]);
    expect(ric).toHaveBeenCalledTimes(1);
    expect(ric.mock.calls[0][1]).toEqual({ timeout: 2000 });
    ric.mock.calls[0][0]();
    expect(out.map(([k]) => k)).toEqual(["input", "input"]);
  });

  it("observers absent: no throw, stats say unsupported", () => {
    vi.stubGlobal("PerformanceObserver", undefined);
    const { obs } = setup();
    expect(() => obs.start()).not.toThrow();
    expect(obs.stats()).toEqual({ eventTiming: false, loaf: false, handlerMs: 0 });
  });

  it("stats report support and handler time", () => {
    fakePO(["event", "long-animation-frame"]);
    const { obs } = setup();
    obs.start();
    expect(obs.stats()).toMatchObject({ eventTiming: true, loaf: true });
  });

  it("handler over 4 ms: capture.selfoff and every observer disconnected", () => {
    const po = fakePO(["event", "long-animation-frame"]);
    let t = 0;
    const { obs, out } = setup(() => t);
    obs.start();
    po.deliver("event", [{ duration: 250, interactionId: 1, get target() { t += 5; return null; } }]);
    obs.flush();
    expect(out.find(([k]) => k === "capture.selfoff")).toEqual(["capture.selfoff", { observer: "input", handlerMs: 5, fgPct: expect.any(Number) }]);
    expect(po.made.every((m) => m.disconnect.mock.calls.length > 0)).toBe(true);
    obs.start();
    expect(po.made).toHaveLength(2);
  });

  it("flush cost (name walk + sink) counts toward the guard", () => {
    const po = fakePO(["event"]);
    let t = 0;
    const out: [string, unknown][] = [];
    const { obs } = setup(() => t, { sink: (kind, meta) => { t += 5; out.push([kind, meta.observer]); } });
    obs.start();
    po.deliver("event", [{ duration: 250, interactionId: 1, target: null }]);
    obs.flush();
    expect(obs.stats().handlerMs).toBe(5);
    expect(po.made[0].disconnect).toHaveBeenCalled();
    obs.flush();
    expect(out).toEqual([["input", undefined], ["capture.selfoff", "input"]]);
  });

  it("frame/scroll flush cost is blamed on its own kind", () => {
    const po = fakePO(["long-animation-frame"]);
    let t = 0;
    const out: [string, unknown][] = [];
    const { obs } = setup(() => t, { sink: (kind, meta) => { t += 5; out.push([kind, meta.observer]); } });
    obs.start();
    po.deliver("long-animation-frame", [{ duration: 90, blockingDuration: 60 }]);
    obs.flush();
    obs.flush();
    expect(out).toEqual([["frame", undefined], ["capture.selfoff", "frame"]]);
  });

  it("one Event Timing observer; its whole callback (onEvent too) is guarded, onEvent keeps flowing after self-off", () => {
    const po = fakePO(["event", "long-animation-frame"]);
    let t = 0;
    const seen: number[] = [];
    const out: string[] = [];
    const { obs } = setup(() => t, {
      onEvent: (es) => { t += 5; for (const e of es) seen.push(e.interactionId ?? 0); },
      sink: (kind) => out.push(kind),
    });
    obs.start();
    expect(po.made.filter((m) => m.type === "event")).toHaveLength(1);
    po.deliver("event", [{ duration: 250, interactionId: 1, target: null }]);
    po.deliver("event", [{ duration: 300, interactionId: 2, target: null }]);
    obs.flush();
    expect(seen).toEqual([1, 2]);
    expect(obs.stats().handlerMs).toBe(10);
    expect(out).toEqual(["input", "capture.selfoff"]);
    expect(po.made.find((m) => m.type === "event")!.disconnect).not.toHaveBeenCalled();
    expect(po.made.find((m) => m.type === "long-animation-frame")!.disconnect).toHaveBeenCalled();
    obs.stop();
    expect(po.made.find((m) => m.type === "event")!.disconnect).toHaveBeenCalled();
  });

  it("rows collected under one actor are dropped when flushed under another", () => {
    const po = fakePO(["event"]);
    let actor = "chatter:7";
    const { obs, out } = setup(() => 0, { actor: () => actor });
    obs.start();
    po.deliver("event", [{ duration: 250, interactionId: 1, target: null }]);
    actor = "chatter:8";
    po.deliver("event", [{ duration: 250, interactionId: 2, target: null }]);
    obs.flush();
    expect(out).toEqual([["input", { durationMs: 250 }]]);
  });

  it.each([
    ["inside the rolling minute: trips", 61_000, 1],
    ["older than a minute: no trip", 91_000, 0],
  ])("guard budget is a rolling 60 s window: %s", (_n, laterFg, trips) => {
    const po = fakePO(["long-animation-frame"]);
    let t = 0;
    let fg = 30_000;
    const out: string[] = [];
    const { obs } = setup(() => t, { fgNow: () => fg, sink: (kind) => out.push(kind) });
    obs.start();
    const entry = { get blockingDuration() { t += 4; return 0; }, duration: 0 };
    for (let i = 0; i < 150; i++) po.deliver("long-animation-frame", [entry]);
    fg = laterFg;
    po.deliver("long-animation-frame", [entry]);
    obs.flush();
    expect(out.filter((k) => k === "capture.selfoff")).toHaveLength(trips);
  });

  it("handlers above 1 % of foreground time over 60 s: self-off", () => {
    const po = fakePO(["long-animation-frame"]);
    let t = 0;
    const { obs, out } = setup(() => t);
    obs.start();
    const slowEntry = { get blockingDuration() { t += 3; return 0; }, duration: 0 };
    for (let i = 0; i < 250; i++) po.deliver("long-animation-frame", [slowEntry]);
    obs.flush();
    const off = out.filter(([k]) => k === "capture.selfoff");
    expect(off).toHaveLength(1);
    expect(off[0][1]).toMatchObject({ observer: "frame" });
    expect(off[0][1].fgPct as number).toBeGreaterThanOrEqual(1);
  });

  it("rolling cap: never more than max in any window", () => {
    const allow = rollingCap(600, 600_000);
    const first = Array.from({ length: 600 }, () => allow(599_999)).filter(Boolean).length;
    const second = Array.from({ length: 600 }, () => allow(600_000)).filter(Boolean).length;
    expect([first, second]).toEqual([600, 0]);
    expect(allow(1_199_999)).toBe(true);
  });

  it("scroll sampler records frame gaps over 50 ms while scrolling", () => {
    vi.stubGlobal("PerformanceObserver", undefined);
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => frames.push(cb));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(performance, "now").mockReturnValue(0);
    const { obs, out } = setup();
    obs.start();
    window.dispatchEvent(new Event("scroll"));
    for (const at of [16, 32, 112, 128, 144, 160]) frames.shift()!(at);
    expect(frames).toHaveLength(0);
    obs.flush();
    expect(out).toEqual([["scroll", { gapMs: 80 }]]);
  });

  function scrollRig() {
    vi.stubGlobal("PerformanceObserver", undefined);
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => frames.push(cb));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    let now = 0;
    vi.spyOn(performance, "now").mockImplementation(() => now);
    const { obs, out } = setup();
    obs.start();
    return { frames, out, obs, at: (ms: number) => { now = ms; } };
  }

  it("rAF resumed after a background stretch: no gap logged", () => {
    const r = scrollRig();
    window.dispatchEvent(new Event("scroll"));
    r.frames.shift()!(16);
    r.frames.shift()!(10_016);
    r.obs.flush();
    expect(r.out).toEqual([]);
  });

  it("hide resets the frame baseline", () => {
    const r = scrollRig();
    let state: DocumentVisibilityState = "visible";
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
    window.dispatchEvent(new Event("scroll"));
    r.frames.shift()!(16);
    state = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    state = "visible";
    r.at(10_000);
    window.dispatchEvent(new Event("scroll"));
    r.frames.pop()!(10_016);
    r.frames.pop()!(10_032);
    r.obs.flush();
    expect(r.out).toEqual([]);
  });

  it("registry: data-track and role:button names kept, unknown dropped", () => {
    expect(perfMeta("input", { name: "send", durationMs: 250 })).toEqual({ name: "send", durationMs: 250 });
    expect(perfMeta("input", { name: "role:button", durationMs: 250 })).toEqual({ name: "role:button", durationMs: 250 });
    expect(perfMeta("input", { name: "Sentinel_Q7", durationMs: 250 })).toEqual({ durationMs: 250 });
    expect(perfMeta("input", { name: "button", durationMs: 250 })).toEqual({ durationMs: 250 });
  });

  it.each([
    ["nearest data-track ancestor", '<div data-track="send"><button><span data-hit>x</span></button></div>', "send"],
    ["unregistered data-track falls to role", '<div data-track="Sentinel_Q7"><button data-hit>x</button></div>', "role:button"],
    ["explicit ARIA role", '<div role="checkbox"><span data-hit>x</span></div>', "role:checkbox"],
    ["no role: tag", '<div><span data-hit>secret</span></div>', "role:span"],
    ["unregistered tag: no name", '<section data-hit>secret</section>', ""],
  ])("inputName: %s", (_n, html, want) => {
    document.body.innerHTML = html;
    expect(inputName(document.querySelector("[data-hit]"))).toBe(want);
  });
});

async function bootPerf(types: string[], json?: unknown) {
  vi.useFakeTimers();
  const cbs = new Map<string, Cb>();
  const pending: object[] = [];
  class FakeObserver {
    static supportedEntryTypes = types;
    cb: Cb;
    constructor(cb: Cb) { this.cb = cb; }
    observe(o: { type: string }) { cbs.set(o.type, this.cb); }
    disconnect() {}
    takeRecords() { return pending.splice(0); }
  }
  vi.stubGlobal("PerformanceObserver", FakeObserver);
  const fetch = vi.fn(async (_u: string, _i: RequestInit) => ({
    status: 200, headers: new Headers(), json: async () => ({ ok: true, v: 2, accepted: 1, capture: true }),
  }));
  vi.stubGlobal("fetch", fetch);
  vi.resetModules();
  const store = memoryStore();
  vi.doMock("./perfOutbox", async (orig) => ({ ...(await orig<typeof import("./perfOutbox")>()), idbStore: () => store }));
  if (json) vi.doMock("./perfKinds.json", () => ({ default: json }));
  const perf = await import("./perfLog");
  const { setPerfIdentity } = await import("./perfIdentity");
  const deliver = (type: string, entries: object[]) => cbs.get(type)!({ getEntries: () => entries });
  const kinds = () => perf.perfSnapshot().map((e) => e.kind);
  const wire = async () => JSON.stringify([await store.list(), fetch.mock.calls.map((c) => c[1].body)]);
  return { perf, setPerfIdentity, deliver, pending, types: () => [...cbs.keys()], kinds, wire };
}

describe("perfLog wiring", () => {
  it("pagehide flushes queued rows and taken records through the input path", async () => {
    const b = await bootPerf(["event"]);
    b.setPerfIdentity("chatter", "7");
    b.deliver("event", [{ duration: 250, interactionId: 1, target: null }]);
    b.pending.push({ duration: 300, interactionId: 2, target: null });
    window.dispatchEvent(new Event("pagehide"));
    expect(b.kinds().filter((k) => k === "input")).toHaveLength(2);
    expect(b.kinds()).toContain("interaction.slow");
  });

  it("captured as chatter 7, flushed as chatter 8: no row under 8", async () => {
    const b = await bootPerf(["event"]);
    b.setPerfIdentity("chatter", "7");
    await vi.advanceTimersByTimeAsync(10_000);
    b.deliver("event", [{ duration: 250, interactionId: 1, target: null }]);
    b.setPerfIdentity("chatter", "8");
    await vi.advanceTimersByTimeAsync(12_000);
    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(b.kinds()).not.toContain("input");
    expect(await b.wire()).not.toContain('\\"kind\\":\\"input\\"');
    expect(await b.wire()).not.toContain('"kind":"input"');
  });

  it("observer kinds capped at 600 per rolling 10 min on the shared emit path", async () => {
    const b = await bootPerf([]);
    let n = 0;
    b.perf.perfLogSubscribe((e) => { if (e.kind === "frame") n += 1; });
    for (let i = 0; i < 700; i++) b.perf.perfLog(b.perf.perfOpId("frame"), "frame", "done", { blockingMs: 60 });
    expect(n).toBe(600);
  });

  it("observer kinds removed from the registry: imports fine, those observers stay off", async () => {
    const reg = (await import("./perfKinds.json")).default as { kinds: Record<string, unknown> };
    const kinds = { ...reg.kinds };
    for (const k of ["input", "frame", "scroll", "capture.selfoff", "interaction.slow"]) delete kinds[k];
    const b = await bootPerf(["event", "long-animation-frame"], { ...reg, kinds });
    expect(b.types()).toEqual(["event"]);
    b.deliver("event", [{ duration: 250, interactionId: 1, target: null }]);
    window.dispatchEvent(new Event("pagehide"));
    expect(b.kinds()).not.toContain("input");
    const { inputName: name } = await import("./perfObservers");
    document.body.innerHTML = '<button data-hit>x</button>';
    expect(name(document.querySelector("[data-hit]"))).toBe("");
  });

  it("only one Event Timing observer", async () => {
    const types: string[] = [];
    class FakeObserver {
      static supportedEntryTypes = ["event", "long-animation-frame"];
      observe(o: { type: string }) { types.push(o.type); }
      disconnect() {}
    }
    vi.stubGlobal("PerformanceObserver", FakeObserver);
    vi.resetModules();
    await import("./perfLog");
    expect(types.filter((t) => t === "event")).toHaveLength(1);
  });

  it("__perfObserversOff: no observer starts", async () => {
    const w = window as Window & { __perfObserversOff?: boolean };
    w.__perfObserversOff = true;
    onTestFinished(() => { delete w.__perfObserversOff; });
    const b = await bootPerf(["event", "long-animation-frame"]);
    expect(b.types()).toEqual([]);
  });

  it("__perfObserversOff as a kind list: only that kind stays off", async () => {
    const w = window as Window & { __perfObserversOff?: string[] };
    w.__perfObserversOff = ["frame"];
    onTestFinished(() => { delete w.__perfObserversOff; });
    const b = await bootPerf(["event", "long-animation-frame"]);
    expect(b.types()).toEqual(["event"]);
  });
  it("onFrames defers topScripts to idle flush and includes renderMs, styleMs, hadInput, route and tabAgeS", () => {
    const po = fakePO(["event", "long-animation-frame"]);
    const { obs, out } = setup(() => 0, { route: () => "/messages-pro/10/20", tabAgeS: () => 420 });
    obs.start();
    const urlCtor = vi.spyOn(globalThis, "URL");
    po.deliver("long-animation-frame", [{
      startTime: 100, duration: 150, blockingDuration: 100, renderStart: 200, styleAndLayoutStart: 220,
      firstUIEventTimestamp: 95,
      scripts: [{ duration: 60, sourceURL: `${window.location.origin}/_next/static/chunks/app.js`, sourceFunctionName: "onClick", invokerType: "event-listener" }],
    }]);
    expect(urlCtor).not.toHaveBeenCalled();
    urlCtor.mockRestore();
    po.deliver("event", [{
      startTime: 500, processingStart: 525.4, processingEnd: 610.9, duration: 280, interactionId: 7, target: null,
    }]);
    obs.flush();
    expect(out[0]).toEqual(["frame", {
      blockingMs: 100, durationMs: 150, renderMs: 50, styleMs: 30, hadInput: true,
      s1File: "app.js", s1Fn: "onClick", s1Inv: "event-listener", s1Ms: 60,
      route: "/messages-pro/10/20", tabAgeS: 420,
    }]);
    expect(out[1][0]).toBe("input");
    expect(out[1][1]).toMatchObject({
      durationMs: 280, inputMs: 25.4, procMs: 85.5, route: "/messages-pro/10/20", tabAgeS: 420,
    });
  });

  it("recordSlow skips DOM walk for non-interaction and sub-threshold event entries", async () => {
    const b = await bootPerf(["event"]);
    b.setPerfIdentity("chatter", "7");
    document.body.innerHTML = '<button id="b">x</button>';
    const btn = document.getElementById("b")!;
    const getAttr = vi.spyOn(Element.prototype, "getAttribute");
    b.deliver("event", [
      { duration: 300, interactionId: 0, target: btn },
      { duration: 150, interactionId: 1, target: btn },
    ]);
    expect(getAttr).not.toHaveBeenCalled();
    b.deliver("event", [{ startTime: 100, processingStart: 120, processingEnd: 260, duration: 310, interactionId: 2, target: btn }]);
    window.dispatchEvent(new Event("pagehide"));
    const slow = b.perf.perfSnapshot().find((e) => e.kind === "interaction.slow");
    expect(slow?.meta).toMatchObject({ name: "button", count: 1, maxMs: 310, maxInputMs: 20, maxProcMs: 140 });
    expect(typeof slow?.meta?.tabAgeS).toBe("number");
  });

  it("tab.open populates startMs and tabAgeS, and perfRouteChange redacts dynamic segments", async () => {
    window.history.replaceState({}, "", "/messages-pro/999/888");
    const b = await bootPerf([]);
    const tab = b.perf.perfSnapshot().find((e) => e.kind === "tab");
    expect(tab?.startMs).toBeGreaterThan(0);
    expect(tab?.meta?.tabAgeS).toBe(0);
    b.perf.perfRouteChange("/messages-pro/999/888", "/analytics/secret-acct", 48.7);
    b.perf.perfRouteChange("/of-manager/acct-1/chats", "/of-manager/acct-1/vault", 12);
    const rcs = b.perf.perfSnapshot().filter((e) => e.kind === "route.change");
    expect(rcs).toHaveLength(1);
    expect(rcs[0]?.meta).toMatchObject({ from: "/messages-pro/{id}/{id}", to: "/analytics/{id}", ms: 49 });
  });

  it("chat.*, wait.* and model.switch events auto-attach redacted route and tabAgeS", async () => {
    window.history.replaceState({}, "", "/messages-pro/acct-secret/fan-secret");
    const b = await bootPerf([]);
    b.perf.perfLog(b.perf.perfOpId("chat.open"), "chat.open", "done", { fgMs: 120 });
    b.perf.perfLog(b.perf.perfOpId("wait.inbox.grey"), "wait.inbox.grey", "done", { fgMs: 300 });
    b.perf.perfLog(b.perf.perfOpId("model.switch"), "model.switch", "done", { fgMs: 45 });
    const snap = b.perf.perfSnapshot();
    for (const kind of ["chat.open", "wait.inbox.grey", "model.switch"]) {
      const ev = snap.find((e) => e.kind === kind);
      expect(ev?.meta).toMatchObject({ route: "/messages-pro/{id}/{id}", tabAgeS: expect.any(Number) });
      expect(JSON.stringify(ev?.meta)).not.toContain("secret");
    }
  });

  it("detached click target (Chrome null e.target) falls back to pointerdown interactive target", async () => {
    const b = await bootPerf(["event"]);
    b.setPerfIdentity("chatter", "7");
    document.body.innerHTML = '<button data-track="sidebar-toggle"><svg id="ico"></svg></button>';
    const ico = document.getElementById("ico")!;
    const down = new Event("pointerdown", { bubbles: true });
    ico.dispatchEvent(down);
    document.body.innerHTML = "";
    const t = down.timeStamp + 80;
    b.deliver("event", [{ startTime: t, processingStart: t + 5, processingEnd: t + 140, duration: 280, interactionId: 9, target: null }]);
    window.dispatchEvent(new Event("pagehide"));
    const slow = b.perf.perfSnapshot().find((e) => e.kind === "interaction.slow");
    const inp = b.perf.perfSnapshot().find((e) => e.kind === "input");
    expect(slow?.meta?.name).toBe("sidebar-toggle");
    expect(inp?.meta?.name).toBe("sidebar-toggle");
  });

  it("a detached entry that started before the last pointerdown is not credited to that later control", async () => {
    const b = await bootPerf(["event"]);
    b.setPerfIdentity("chatter", "7");
    document.body.innerHTML = '<button data-track="sidebar-toggle" id="later">x</button>';
    const down = new Event("pointerdown", { bubbles: true });
    document.getElementById("later")!.dispatchEvent(down);
    const t = down.timeStamp - 200;
    b.deliver("event", [{ startTime: t, processingStart: t + 5, processingEnd: t + 140, duration: 280, interactionId: 9, target: null }]);
    window.dispatchEvent(new Event("pagehide"));
    const snap = b.perf.perfSnapshot();
    expect(snap.find((e) => e.kind === "interaction.slow")?.meta?.name).toBeUndefined();
    expect(snap.find((e) => e.kind === "input")?.meta?.name).toBeUndefined();
  });

  it("flush stops parsing queued LoAF frames once guard trips self-off mid-batch", () => {
    const po = fakePO(["long-animation-frame"]);
    let t = 0;
    const out: string[] = [];
    const { obs } = setup(() => t, { sink: (kind) => { t += 5; out.push(kind); } });
    obs.start();
    const urlCtor = vi.spyOn(globalThis, "URL");
    const frame = {
      duration: 90, blockingDuration: 60,
      scripts: [{ duration: 50, sourceURL: `${window.location.origin}/_next/static/chunks/app.js`, invokerType: "event-listener" }],
    };
    po.deliver("long-animation-frame", [frame, frame, frame]);
    obs.flush();
    expect(out).toEqual(["frame"]);
    expect(urlCtor).toHaveBeenCalledTimes(1);
  });
});

describe("capture.stats", () => {
  it("fills eventTiming, loaf and handlerMs", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("PerformanceObserver", undefined);
    vi.stubGlobal("fetch", vi.fn(async () => ({
      status: 200, headers: new Headers(), json: async () => ({ ok: true, v: 2, accepted: 1, capture: true }),
    })));
    vi.resetModules();
    const store = memoryStore();
    vi.doMock("./perfOutbox", async (orig) => ({ ...(await orig<typeof import("./perfOutbox")>()), idbStore: () => store }));
    await import("./perfV2Runtime");
    const perf = await import("./perfLog");
    const { setPerfIdentity } = await import("./perfIdentity");
    setPerfIdentity("chatter", "7");
    await vi.advanceTimersByTimeAsync(10_000);
    vi.doUnmock("./perfOutbox");
    const stats = perf.perfSnapshot().find((e) => e.kind === "capture.stats");
    expect(stats?.meta).toMatchObject({ eventTiming: false, loaf: false, handlerMs: 0 });
  });
});
