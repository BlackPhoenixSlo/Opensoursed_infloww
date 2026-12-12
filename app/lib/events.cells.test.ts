import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RelayError } from "./relay";
import type { CellMap } from "./cellInbox";
import { APPLY_WINDOW_MS } from "./eventBusReducer";
import { renewGap } from "./actorRenew";
import { fakeRelay, moneyToast } from "../test-support/fakeRelay";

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
  vi.spyOn(Math, "random").mockReturnValue(0);
  FakeEventSource.all = [];
  grey.mockClear();
  live.mockClear();
  ups = [];
  map = MAP;
  load.mockReset().mockResolvedValue(MAP);
  vi.stubGlobal("EventSource", FakeEventSource);
  renewStatus = 200;
  renewHeld = null;
  freshPasses = 0;
  renewAt = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url !== "/auth/actor") return new Response(null, { status: 404 });
    renewAt.push(Date.now());
    await renewHeld;
    if (renewStatus === 200) freshPasses++;
    return new Response(null, { status: renewStatus });
  }));
  vi.stubGlobal("performance", {
    timeOrigin: 0,
    now: () => Date.now(),
    getEntriesByType: (type: string) => type === "navigation" ? [{ nextHopProtocol: "h2" }] : [],
  });
});
let renewStatus = 200;
let renewHeld: Promise<void> | null = null;
let freshPasses = 0;
let renewAt: number[] = [];
let bus: { unwatch(): void } | null = null;
afterEach(async () => {
  bus?.unwatch();
  bus = null;
  (await import("./actorRenew")).resetActorRenewal();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

async function started() {
  const { eventBus } = await import("./events");
  bus = eventBus;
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
    bus.unwatch();
  });

  it("a silent Cell stream reopens with its own cursor; the other Cells' streams stay", async () => {
    const bus = await started();
    for (const c of ["c0", "s01", "s02"]) { of(c).onopen?.(); of(c).emit("toasts", `${c}.1`); }
    const [c0, s01, s02] = ["c0", "s01", "s02"].map(of);
    for (let t = 0; t < 50_000; t += 10_000) { vi.advanceTimersByTime(10_000); c0.emit("ping", "", "{}"); s02.emit("ping", "", "{}"); }
    expect(s01.readyState).toBe(2);
    expect(of("s01").url).toBe("/events?scope=all&lease=1&last_event_id=s01.1&cell=s01");
    expect([of("c0"), of("s02")]).toEqual([c0, s02]);
    bus.unwatch();
  });
});

describe("planned reopens never grey a healthy Cell", () => {
  const greyed = () => grey.mock.calls.filter(([ids]) => (ids as string[]).length).map(([ids]) => ids);
  const sockets = (cell: string) => FakeEventSource.all.filter((e) => e.url.includes(`cell=${cell}`));
  const latest = (cell: string) => sockets(cell).at(-1)!;
  async function allLive() {
    const bus = await started();
    for (const c of ["c0", "s01", "s02"]) { of(c).onopen?.(); of(c).emit("toasts", `${c}.1`); }
    grey.mockClear();
    return bus;
  }

  it("a Creator switch rescopes two Cells: no grey, the switched Creator reads live again on its first frame", async () => {
    const bus = await allLive();
    const seen: boolean[] = [];
    bus.onStateChange((up) => seen.push(up), "20");
    bus.setScope("model:20");
    vi.advanceTimersByTime(50);
    expect(of("s02").url).toContain("scope=model%3A20");
    of("s02").onopen?.();
    of("s02").emit("ping", "", "{}");
    expect(greyed()).toEqual([]);
    expect(seen).toEqual([true, false, true]);
    bus.unwatch();
  });

  it("idle and wake reopen every Cell: no grey", async () => {
    const bus = await allLive();
    bus.idle(true);
    for (const c of ["c0", "s01", "s02"]) { of(c).onopen?.(); of(c).emit("ping", "", "{}"); }
    bus.idle(false);
    expect(greyed()).toEqual([]);
    bus.unwatch();
  });

  it("a Cell already down stays grey through a Creator switch until a frame arrives", async () => {
    const bus = await allLive();
    const s02 = of("s02");
    s02.readyState = 2;
    s02.onerror?.();
    expect(greyed().at(-1)).toEqual(["20"]);
    bus.setScope("model:20");
    vi.advanceTimersByTime(50);
    expect(grey.mock.calls.at(-1)).toEqual([["20"]]);
    of("s02").onopen?.();
    expect(grey.mock.calls.at(-1)).toEqual([["20"]]);
    of("s02").emit("ping", "", "{}");
    expect(grey.mock.calls.at(-1)).toEqual([[]]);
    bus.unwatch();
  });

  it("a planned reopen that never gets a frame greys at STALE_MS", async () => {
    const bus = await allLive();
    bus.setScope("model:20");
    vi.advanceTimersByTime(50);
    of("s02").onopen?.();
    for (let t = 0; t < 40_000; t += 10_000) { vi.advanceTimersByTime(10_000); of("c0").emit("ping", "", "{}"); }
    expect(greyed()).toEqual([]);
    vi.advanceTimersByTime(10_000);
    expect(greyed().at(-1)).toEqual(["20"]);
    bus.unwatch();
  });

  it.each<[string, (es: FakeEventSource) => void]>([
    ["errors in CONNECTING every 20 s", (es) => { es.readyState = 0; es.onerror?.(); }],
    ["errors then opens empty every 20 s", (es) => { es.readyState = 0; es.onerror?.(); es.readyState = 1; es.onopen?.(); }],
  ])("a frameless socket that %s is reopened at STALE_MS", async (_n, flap) => {
    const bus = await allLive();
    const s01 = of("s01");
    for (let t = 0; t < 60_000; t += 10_000) {
      vi.advanceTimersByTime(10_000);
      of("c0").emit("ping", "", "{}");
      of("s02").emit("ping", "", "{}");
      if (t % 20_000 === 0 && s01.readyState !== 2) flap(s01);
    }
    expect(s01.readyState).toBe(2);
    expect(sockets("s01")).toHaveLength(2);
    expect(latest("s01").url).toBe("/events?scope=all&lease=1&last_event_id=s01.1&cell=s01");
    bus.unwatch();
  });

  it("a replaced socket's late error or frame is ignored", async () => {
    const bus = await allLive();
    const old = of("s02");
    bus.setScope("model:20");
    vi.advanceTimersByTime(50);
    of("s02").onopen?.();
    of("s02").emit("ping", "", "{}");
    live.mockClear();
    const opened = sockets("s02").length;
    old.onerror?.();
    old.emit("toasts", "stale.1");
    expect(live).not.toHaveBeenCalledWith("s02", false);
    expect(greyed()).toEqual([]);
    expect(bus.isConnected("20")).toBe(true);
    expect(sockets("s02")).toHaveLength(opened);
    bus.unwatch();
  });
});

describe("a Cell stream refused for a stale pass", () => {
  const renews = () => vi.mocked(fetch).mock.calls.filter(([u]) => u === "/auth/actor").length;
  const opens = (cell: string) => FakeEventSource.all.filter((e) => e.url.includes(`cell=${cell}`));
  const refuse = (es: FakeEventSource) => { es.readyState = 2; es.onerror?.(); };
  const visible = () => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
    document.dispatchEvent(new Event("visibilitychange"));
  };
  async function live(cells = ["c0", "s01", "s02"]) {
    const bus = await started();
    for (const c of cells) { of(c).onopen?.(); of(c).emit("toasts", `${c}.1`); }
    await vi.advanceTimersByTimeAsync(0);
    vi.mocked(fetch).mockClear();
    return bus;
  }
  async function stalePass(ms: number) {
    for (let t = 0; t < ms; t += 1_000) {
      await vi.advanceTimersByTimeAsync(1_000);
      if (!freshPasses) for (const es of opens("s01")) if (es.readyState === 1) refuse(es);
    }
  }
  async function refusedRenewFailed() {
    renewStatus = 503;
    const bus = await live();
    refuse(of("s01"));
    await vi.advanceTimersByTimeAsync(0);
    expect(renews()).toBe(1);
    return bus;
  }

  it("renews the pass once and reopens within a second from its cursor", async () => {
    const bus = await live();
    refuse(of("s01"));
    await vi.advanceTimersByTimeAsync(1_000);
    expect(renews()).toBe(1);
    expect(opens("s01")).toHaveLength(2);
    expect(of("s01").url).toBe("/events?scope=all&lease=1&last_event_id=s01.1&cell=s01");
    bus.unwatch();
  });

  it("a grant change refuses every tab at once: this tab's renew waits its own spread (0-5 s)", async () => {
    vi.mocked(Math.random).mockReturnValue(1);
    const bus = await live();
    refuse(of("s01"));
    await vi.advanceTimersByTimeAsync(4_999);
    expect(renews()).toBe(0);
    await vi.advanceTimersByTimeAsync(1);
    expect(renews()).toBe(1);
    bus.unwatch();
  });

  it("Cell outage with Control up: renew works, still refused, five wakes: one renew in total", async () => {
    const bus = await live();
    refuse(of("s01"));
    await vi.advanceTimersByTimeAsync(0);
    for (let i = 0; i < 5; i++) {
      refuse(of("s01"));
      for (const fn of ups) fn("s01");
      await vi.advanceTimersByTimeAsync(4_000);
      window.dispatchEvent(new Event("online"));
    }
    await vi.advanceTimersByTimeAsync(60_000);
    expect(renews()).toBe(1);
    bus.unwatch();
  });

  it("Control down: no loop under the probe's kicks; online inside 30 s asks nothing; at 30 s one ask", async () => {
    const bus = await refusedRenewFailed();
    for (let i = 0; i < 10; i++) {
      await vi.advanceTimersByTimeAsync(2_000);
      for (const fn of ups) fn("s01");
      refuse(of("s01"));
    }
    window.dispatchEvent(new Event("online"));
    await vi.advanceTimersByTimeAsync(0);
    expect(renews()).toBe(1);
    await stalePass(11_000);
    expect(renews()).toBe(2);
    for (let i = 0; i < 5; i++) { visible(); await vi.advanceTimersByTimeAsync(500); }
    expect(renews()).toBe(2);
    bus.unwatch();
  });

  it("a wake while the renew waits: no second POST, no reopen; when it lands: exactly one reopen", async () => {
    let release!: () => void;
    renewHeld = new Promise((r) => { release = r; });
    const bus = await live();
    refuse(of("s01"));
    await vi.advanceTimersByTimeAsync(0);
    const before = opens("s01").length;
    window.dispatchEvent(new Event("online"));
    visible();
    await vi.advanceTimersByTimeAsync(0);
    expect(renews()).toBe(1);
    expect(opens("s01")).toHaveLength(before);
    release();
    await vi.advanceTimersByTimeAsync(0);
    expect(opens("s01")).toHaveLength(before + 1);
    bus.unwatch();
  });

  it("a failed renew asks again 30 s after it failed; Control back: the stream reopens with no click, keepFresh never ran", async () => {
    const timeouts = vi.spyOn(globalThis, "setTimeout");
    const keptFresh = () => timeouts.mock.calls.some(([, ms]) => ms === renewGap(Infinity, 0));
    const bus = await refusedRenewFailed();
    renewStatus = 200;
    await stalePass(5_000);
    visible();
    await stalePass(24_000);
    expect(renews()).toBe(1);
    expect(open().some((e) => e.url.includes("cell=s01"))).toBe(false);
    await stalePass(1_000);
    expect(renews()).toBe(2);
    await vi.advanceTimersByTimeAsync(0);
    of("s01").onopen?.();
    expect(of("s01").url).toBe("/events?scope=all&lease=1&last_event_id=s01.1&cell=s01");
    expect(keptFresh()).toBe(false);
    await (await import("./actorRenew")).fetchRenewing("/x", {});
    await vi.advanceTimersByTimeAsync(0);
    expect(keptFresh()).toBe(true);
    bus.unwatch();
  });

  it("signed out (401): one POST, then no more asks for minutes whatever wakes", async () => {
    renewStatus = 401;
    const bus = await live();
    refuse(of("s01"));
    for (let t = 0; t < 180_000; t += 10_000) {
      await stalePass(10_000);
      window.dispatchEvent(new Event("online"));
      visible();
    }
    expect(renews()).toBe(1);
    bus.unwatch();
  });

  it("three wakes inside 30 s of a failed renew: one POST", async () => {
    const bus = await refusedRenewFailed();
    for (const gap of [5_000, 5_000, 10_000]) {
      await vi.advanceTimersByTimeAsync(gap);
      window.dispatchEvent(new Event("online"));
      visible();
    }
    await vi.advanceTimersByTimeAsync(0);
    expect(renews()).toBe(1);
    bus.unwatch();
  });

  it("Control down for minutes: asks never closer than 30 s, and keep asking", async () => {
    const bus = await refusedRenewFailed();
    const at: number[] = [0];
    let seen = 1;
    for (let t = 0; t < 300_000; t += 1_000) {
      await stalePass(1_000);
      if (t % 7_000 === 0) { window.dispatchEvent(new Event("online")); for (const fn of ups) fn("s01"); }
      if (renews() > seen) { seen = renews(); at.push(t + 1_000); }
    }
    expect(at.slice(1).every((t, i) => t - at[i] >= 30_000)).toBe(true);
    expect(seen).toBeGreaterThanOrEqual(5);
    bus.unwatch();
  });

  it("three Cell streams refused, Control down for minutes: one POST per round for the window", async () => {
    const draws = [0, 0.5, 0.99];
    let n = 0;
    const random = vi.spyOn(Math, "random").mockImplementation(() => draws[n++ % draws.length]);
    const cells = ["s01", "s02", "s03"];
    map = { ...MAP, cells, accounts: cells.map((cell, i) => ({ platform: "onlyfans", account_id: String(i), cell })) };
    renewStatus = 503;
    const bus = await live(["c0", ...cells]);
    renewAt = [];
    for (const c of cells) refuse(of(c));
    for (let t = 0; t < 300_000; t += 500) {
      await vi.advanceTimersByTimeAsync(500);
      for (const es of open()) if (!es.url.includes("cell=c0")) refuse(es);
    }
    random.mockRestore();
    expect(renewAt.length).toBeGreaterThanOrEqual(4);
    expect(renewAt.slice(1).map((t, i) => t - renewAt[i]).every((g) => g >= 30_000)).toBe(true);
    bus.unwatch();
  });

  it("five Cell streams refused at once: one POST, each stream reopens once", async () => {
    const cells = ["s01", "s02", "s03", "s04", "s05"];
    map = { ...MAP, cells, accounts: cells.map((cell, i) => ({ platform: "onlyfans", account_id: String(i), cell })) };
    const bus = await live(["c0", ...cells]);
    for (const c of cells) refuse(of(c));
    await vi.advanceTimersByTimeAsync(0);
    expect(renews()).toBe(1);
    expect(cells.map((c) => opens(c).length)).toEqual([2, 2, 2, 2, 2]);
    bus.unwatch();
  });

  it.each<[string, (m: typeof import("./actorRenew")) => Promise<unknown>]>([
    ["the 5-min timer's", (m) => m.renewActor()],
    ["fetchRenewing's", (m) => m.fetchRenewing("/admin/x", {})],
  ])("%s fresh pass reopens a refused stream at once", async (_n, renew) => {
    const bus = await refusedRenewFailed();
    renewStatus = 200;
    const before = opens("s01").length;
    await renew(await import("./actorRenew"));
    await vi.advanceTimersByTimeAsync(0);
    expect(opens("s01")).toHaveLength(before + 1);
    expect(opens("s02")).toHaveLength(1);
    bus.unwatch();
  });

  it("guard: a healthy rollover (stream ends, browser reconnects) renews nothing", async () => {
    const bus = await live();
    const s01 = of("s01");
    s01.readyState = 0;
    s01.onerror?.();
    s01.readyState = 1;
    s01.onopen?.();
    for (let t = 0; t < 60_000; t += 20_000) { await vi.advanceTimersByTimeAsync(20_000); s01.emit("ping", "", "{}"); }
    expect(renews()).toBe(0);
    expect(opens("s01")).toHaveLength(1);
    bus.unwatch();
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
    bus.idle(true);
    bus.idle(false);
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

  describe("a Creator switch rescopes two Cells' streams", () => {
    async function onModel10() {
      const relays = {
        s01: fakeRelay("a", { accounts: ["10"], cell: { cell: "s01", data_gen: 1 } }),
        s02: fakeRelay("b", { accounts: ["20"], cell: { cell: "s02", data_gen: 1 } }),
      };
      const { eventBus } = await import("./events");
      bus = eventBus;
      const got: Record<string, string[]> = { toasts: [], api2_chat_message: [] };
      for (const t of Object.keys(got)) eventBus.on(t, (e) => got[t].push(String(e.n)));
      eventBus.setScope("model:10");
      vi.advanceTimersByTime(50);
      for (const c of ["s01", "s02"] as const) { of(c).onopen?.(); relays[c].accept(of(c)); }
      return { bus: eventBus, relays, got };
    }

    it("a money frame sent while a Cell's new stream is still opening is delivered once", async () => {
      const { bus, relays, got } = await onModel10();
      relays.s02.publish("toasts", "20", moneyToast(1));
      bus.setScope("model:20");
      relays.s02.publish("toasts", "20", moneyToast(2));
      vi.advanceTimersByTime(50);
      relays.s02.publish("toasts", "20", moneyToast(3));
      for (const c of ["s01", "s02"] as const) relays[c].accept(of(c));
      relays.s02.publish("toasts", "20", moneyToast(4));
      vi.advanceTimersByTime(APPLY_WINDOW_MS);
      expect(of("s02").url).toBe("/events?scope=model%3A20&lease=1&last_event_id=b.2&cell=s02");
      expect(got.toasts).toEqual(["1", "2", "3", "4"]);
    });

    it("no frame is applied twice across switches", async () => {
      const { bus, relays, got } = await onModel10();
      relays.s01.publish("api2_chat_message", "10", { n: 1 });
      relays.s02.publish("toasts", "20", moneyToast(2));
      relays.s02.publish("api2_chat_message", "20", { n: 3 });
      for (const scope of ["model:20", "model:10", "model:20"] as const) {
        bus.setScope(scope);
        vi.advanceTimersByTime(50);
        for (const c of ["s01", "s02"] as const) relays[c].accept(of(c));
        vi.advanceTimersByTime(APPLY_WINDOW_MS);
      }
      expect(Object.values(got).flatMap((ns) => ns.filter((n, i) => ns.indexOf(n) !== i))).toEqual([]);
      expect(got).toEqual({ toasts: ["2"], api2_chat_message: ["1", "3"] });
    });
  });

  it("a resync the bus raises for one Cell's stream names that Cell and its Creators", async () => {
    const bus = await started();
    const got: unknown[] = [];
    bus.on("resync", (e) => got.push(e));
    for (const c of ["c0", "s01", "s02"]) of(c).onopen?.();
    of("c0").emit("toasts", "e1.1");
    bus.idle(true);
    bus.idle(false);
    for (const c of ["c0", "s01", "s02"]) of(c).onopen?.();
    expect(got).toEqual([{ cell: "s01", accounts: ["10"] }, { cell: "s02", accounts: ["20"] }]);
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

  it("a Cell stream rebuilt while idle: waking replays from the idle-start cursor, no lost DM, no sale twice", async () => {
    const bus = await started();
    const got: string[] = [];
    bus.on("toasts", (e) => got.push(`sale ${e.n}`));
    bus.on("api2_chat_message", (e) => got.push(`dm ${e.n}`));
    for (const c of ["c0", "s01", "s02"]) { of(c).onopen?.(); of(c).emit("api2_chat_message", `${c}.1`, '{"n":0}'); }
    got.length = 0;
    bus.idle(true);
    expect(of("s01").url).toBe("/events?scope=money&lease=1&last_event_id=s01.1&cell=s01");
    of("s01").emit("toasts", "s01.3", '{"n":3,"__account_id":"10","toasts":[{"id":3,"type":"purchases"}]}');
    map = { ...MAP, cells: ["s02"] };
    bus.setScope("all");
    map = MAP;
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    expect(of("s01").url).toBe("/events?scope=money&lease=1&last_event_id=s01.3&cell=s01");
    bus.idle(false);
    expect(of("s01").url).toBe("/events?scope=all&lease=1&last_event_id=s01.1&cell=s01");
    const s01 = of("s01");
    s01.onopen?.();
    s01.emit("batch", "s01.3", JSON.stringify([
      { type: "api2_chat_message", data: { n: 2, __account_id: "10" } },
      { type: "toasts", data: { n: 3, __account_id: "10", toasts: [{ id: 3, type: "purchases" }] } },
    ]));
    s01.emit("ping", "", '{"id":"s01.3"}');
    s01.emit("toasts", "s01.4", '{"n":4,"__account_id":"10","toasts":[{"id":3,"type":"purchases"},{"id":4,"type":"tip"}]}');
    vi.advanceTimersByTime(APPLY_WINDOW_MS);
    expect(got).toEqual(["sale 3", "dm 2", "sale 4"]);
    bus.unwatch();
  });

  it("a Cell closed while idle and back after waking resumes from its idle-start cursor, not its money-scope one", async () => {
    const bus = await started();
    bus.on("api2_chat_message", () => {});
    of("s01").onopen?.();
    of("s01").emit("api2_chat_message", "s01.1", '{"n":0}');
    bus.idle(true);
    of("s01").emit("toasts", "s01.3", '{"n":3,"__account_id":"10","toasts":[{"id":3,"type":"purchases"}]}');
    map = { ...MAP, cells: ["s02"] };
    bus.setScope("all");
    expect(of("s01")).toBeUndefined();
    bus.idle(false);
    map = MAP;
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    expect(of("s01").url).toBe("/events?scope=all&lease=1&last_event_id=s01.1&cell=s01");
  });

  it("a Cell cursor that has not moved for over STALE_MS is not resumed when the Cell returns", async () => {
    const bus = await started();
    of("s01").emit("toasts", "e1.7");
    map = { ...MAP, cells: ["s02"] };
    bus.setScope("all");
    vi.setSystemTime(Date.now() + 46_000);
    map = MAP;
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    expect(of("s01").url).toBe("/events?scope=all&lease=1&cell=s01");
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
