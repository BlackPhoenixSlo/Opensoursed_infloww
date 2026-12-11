import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RelayError } from "./relay";
import type { CellMap } from "./cellInbox";

const MAP: CellMap = {
  actor: "admin:1", grant_gen: 1, placement_gen: 2, cells: ["s01", "s02"], control: "c0",
  accounts: [
    { platform: "onlyfans", account_id: "10", cell: "s01" },
    { platform: "onlyfans", account_id: "20", cell: "s02" },
  ],
};
const grey = vi.fn();
let map: CellMap | null;
const load = vi.fn();
const live = vi.fn();
let ups: ((cell: string) => void)[] = [];
vi.mock("./relay", () => ({ RelayError: class extends Error { constructor(public status: number) { super(); } } }));
vi.mock("./cellFlag", () => ({ cellMode: () => true }));
vi.mock("./cellMap", () => ({
  currentCellMap: () => map, loadCellMap: () => load(), onCellMap: () => () => {},
  setStreamGrey: (ids: ReadonlySet<string>) => grey([...ids]),
  noteCellLive: (cell: string, on: boolean) => live(cell, on),
  onCellsUp: (fn: (cell: string) => void) => { ups.push(fn); return () => {}; },
}));

class FakeEventSource {
  static all: FakeEventSource[] = [];
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((m: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  private listeners = new Map<string, ((m: MessageEvent) => void)[]>();
  constructor(public url: string) { FakeEventSource.all.push(this); }
  addEventListener(type: string, fn: (m: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  close() { this.readyState = 2; }
  emit(type: string, lastEventId: string, data = "{}") {
    for (const fn of this.listeners.get(type) ?? []) fn({ data, lastEventId } as MessageEvent);
  }
}

const open = () => FakeEventSource.all.filter((e) => e.readyState === 1);
const of = (cell: string) => open().find((e) => e.url.includes(`cell=${cell}`))!;

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetModules();
  FakeEventSource.all = [];
  grey.mockClear();
  live.mockClear();
  ups = [];
  map = MAP;
  load.mockReset().mockResolvedValue(MAP);
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("performance", {
    timeOrigin: 0,
    now: () => Date.now(),
    getEntriesByType: (type: string) => type === "navigation" ? [{ nextHopProtocol: "h2" }] : [],
  });
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

async function started() {
  const { eventBus } = await import("./events");
  eventBus.on("toasts", () => {});
  eventBus.setScope("all");
  vi.advanceTimersByTime(50);
  return eventBus;
}

describe("a Cell's stream and the Cell-down tracker", () => {
  it("a socket error marks the Cell down; once its probe says up, the stream reopens without waiting out its backoff", async () => {
    const bus = await started();
    for (const c of ["c0", "s01", "s02"]) { of(c).onopen?.(); of(c).emit("toasts", `${c}.1`); }
    expect(live).toHaveBeenCalledWith("s01", true);
    live.mockClear();
    const s01 = of("s01");
    s01.readyState = 2;
    s01.onerror?.();
    expect(live.mock.calls).toEqual([["s01", false]]);
    const opened = () => FakeEventSource.all.filter((e) => e.url.includes("cell=s01")).length;
    expect(opened()).toBe(1);
    for (const fn of ups) fn("s02");
    expect(opened()).toBe(1);
    for (const fn of ups) fn("s01");
    expect(opened()).toBe(2);
    bus.pause();
  });

  it("a silent Cell stream reopens with its own cursor; the other Cells' streams stay", async () => {
    const bus = await started();
    for (const c of ["c0", "s01", "s02"]) { of(c).onopen?.(); of(c).emit("toasts", `${c}.1`); }
    const [c0, s01, s02] = ["c0", "s01", "s02"].map(of);
    for (let t = 0; t < 50_000; t += 10_000) { vi.advanceTimersByTime(10_000); c0.emit("ping", "", "{}"); s02.emit("ping", "", "{}"); }
    expect(s01.readyState).toBe(2);
    expect(of("s01").url).toBe("/events?scope=all&lease=1&last_event_id=s01.1&cell=s01");
    expect([of("c0"), of("s02")]).toEqual([c0, s02]);
    bus.pause();
  });

  it("a pause tears the streams down without marking any Cell down", async () => {
    const bus = await started();
    for (const c of ["c0", "s01", "s02"]) { of(c).onopen?.(); of(c).emit("toasts", `${c}.1`); }
    live.mockClear();
    bus.pause();
    expect(live).not.toHaveBeenCalledWith(expect.anything(), false);
    bus.resume();
  });
});

describe("one stream per Cell", () => {
  it("opens control + each data Cell, routed by ?cell=", async () => {
    await started();
    expect(open().map((e) => e.url)).toEqual([
      "/events?scope=all&lease=1&cell=c0",
      "/events?scope=all&lease=1&cell=s01",
      "/events?scope=all&lease=1&cell=s02",
    ]);
  });

  it("a stalled Cell greys only its Creators; others stay live", async () => {
    const bus = await started();
    for (const c of ["c0", "s01", "s02"]) of(c).emit("toasts", `${c}.1`);
    expect(bus.isConnected()).toBe(true);
    const s01 = vi.fn();
    const s02 = vi.fn();
    const drops = vi.fn();
    bus.onStateChange(s01, "10");
    bus.onStateChange(s02, "20");
    bus.onStreamState(drops);
    s01.mockClear();
    s02.mockClear();

    for (let t = 0; t < 50_000; t += 5_000) {
      of("c0").emit("toasts", "");
      of("s01").emit("toasts", "");
      vi.advanceTimersByTime(5_000);
    }
    expect(bus.isConnected("10")).toBe(true);
    expect(bus.isConnected("20")).toBe(false);
    expect(bus.isConnected()).toBe(false);
    expect(s01).not.toHaveBeenCalled();
    expect(s02).toHaveBeenCalledWith(false);
    expect(drops).toHaveBeenCalledWith({ connected: false, accounts: ["20"] });
    expect(grey).toHaveBeenLastCalledWith(["20"]);
  });

  it("each stream reconnects from its own cursor", async () => {
    const bus = await started();
    of("s01").emit("toasts", "e1.7");
    of("s02").emit("toasts", "e9.3");
    bus.pause();
    bus.resume();
    expect(of("s01").url).toBe("/events?scope=all&lease=1&last_event_id=e1.7&cell=s01");
    expect(of("s02").url).toBe("/events?scope=all&lease=1&last_event_id=e9.3&cell=s02");
  });

  it("model scope streams that Creator's Cell, the other data Cells' badges, and control", async () => {
    const bus = await started();
    bus.setScope("model:20");
    vi.advanceTimersByTime(50);
    expect(open().map((e) => e.url)).toEqual([
      "/events?scope=all&lease=1&cell=c0",
      "/events?scope=badges&lease=1&cell=s01",
      "/events?scope=model%3A20&lease=1&cell=s02",
    ]);
    expect(bus.isConnected("10")).toBe(false);
  });

  it("a stalled badges stream leaves global connected and the grey set alone", async () => {
    const bus = await started();
    bus.setScope("model:20");
    vi.advanceTimersByTime(50);
    for (const c of ["c0", "s01", "s02"]) of(c).emit("ping", "", '{"ts":1}');
    expect(bus.isConnected()).toBe(true);
    const global = vi.fn();
    bus.onStateChange(global);
    global.mockClear();
    for (let t = 0; t < 50_000; t += 5_000) {
      of("c0").emit("ping", "", '{"ts":1}');
      of("s02").emit("ping", "", '{"ts":1}');
      vi.advanceTimersByTime(5_000);
    }
    expect(bus.isConnected()).toBe(true);
    expect(global).not.toHaveBeenCalled();
    expect(grey).toHaveBeenLastCalledWith([]);
    expect(["c0", "s01", "s02"].map((c) => bus.badgesOnly(c))).toEqual([false, true, false]);
  });

  it("switching Creators across Cells reopens only those two Cells' streams", async () => {
    const bus = await started();
    bus.setScope("model:20");
    vi.advanceTimersByTime(50);
    const before = open();
    bus.setScope("model:10");
    vi.advanceTimersByTime(50);
    expect(open().map((e) => e.url)).toEqual([
      "/events?scope=all&lease=1&cell=c0",
      "/events?scope=model%3A10&lease=1&cell=s01",
      "/events?scope=badges&lease=1&cell=s02",
    ]);
    expect(open()[0]).toBe(before[0]);
  });

  it("resumes a Cell cursor after the Cell leaves the plan and returns", async () => {
    const bus = await started();
    of("s01").emit("toasts", "e1.7");
    map = { ...MAP, cells: ["s02"] };
    bus.setScope("all");
    expect(of("s01")).toBeUndefined();
    map = MAP;
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    expect(of("s01").url).toBe("/events?scope=all&lease=1&last_event_id=e1.7&cell=s01");
  });

  it("events from every Cell reach the same listeners", async () => {
    const bus = await started();
    const got: string[] = [];
    bus.on("api2_chat_message", (e) => got.push(String(e.cell)));
    of("s01").emit("api2_chat_message", "a.1", '{"cell":"s01"}');
    of("s02").emit("api2_chat_message", "b.1", '{"cell":"s02"}');
    of("s01").emit("api2_chat_message", "a.2", '{"cell":"s01"}');
    expect(got).toEqual(["s01", "s02", "s01"]);
  });

  it("HTTP/1.1 opens no streams and raises the banner", async () => {
    vi.stubGlobal("performance", {
      getEntriesByType: (t: string) => (t === "resource" ? [{ name: "http://x/auth/cells", nextHopProtocol: "http/1.1" }] : []),
    });
    const bus = await started();
    expect(open()).toEqual([]);
    expect(bus.liveBlocked()).toBe(true);
    expect(bus.isConnected("10")).toBe(false);
  });
});

it("backs off repeated map failures and stops after forbidden", async () => {
  map = null;
  load.mockRejectedValueOnce(new RelayError(503, null, "")).mockRejectedValueOnce(new RelayError(503, null, ""))
    .mockRejectedValue(new RelayError(403, null, ""));
  await started();
  expect(load).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(5_000);
  expect(load).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(5_000);
  expect(load).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(load).toHaveBeenCalledTimes(3);
});

it("retries a forbidden map after the scope is set again", async () => {
  map = null;
  load.mockRejectedValueOnce(new RelayError(403, null, ""));
  const bus = await started();
  await vi.advanceTimersByTimeAsync(0);
  bus.setScope("all");
  expect(load).toHaveBeenCalledTimes(2);
});
