import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { APPLY_WINDOW_MS, RETRY_MAX_MS, RETRY_MIN_MS, STALE_MS } from "./eventBusReducer";
import { fakeRelay, moneyToast } from "../test-support/fakeRelay";

class FakeEventSource {
  static OPEN = 1;
  static CLOSED = 2;
  static all: FakeEventSource[] = [];
  readyState = FakeEventSource.OPEN;
  onopen: (() => void) | null = null;
  onmessage: ((m: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  private listeners = new Map<string, ((m: MessageEvent) => void)[]>();
  constructor(public url: string) { FakeEventSource.all.push(this); }
  addEventListener(type: string, fn: (m: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  close() { this.readyState = FakeEventSource.CLOSED; }
  emit(type: string, lastEventId: string, data = "{}") {
    for (const fn of this.listeners.get(type) ?? []) fn({ data, lastEventId } as MessageEvent);
  }
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetModules();
  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(async () => {
  (await import("./events")).eventBus.unwatch();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function connected() {
  const { eventBus } = await import("./events");
  eventBus.on("toasts", () => {});
  eventBus.setScope("all");
  vi.advanceTimersByTime(50);
  return eventBus;
}

const live = () => FakeEventSource.all.filter((e) => e.readyState === FakeEventSource.OPEN);

describe("eventBus idle window", () => {
  const sale = (id: number) => ({ n: id, toasts: [{ id, type: "purchases" }] });
  async function idleOn() {
    const relay = fakeRelay("e1");
    const { eventBus: bus } = await import("./events");
    const got: Record<string, string[]> = { toasts: [], purchase_notified: [], api2_chat_message: [], resync: [] };
    for (const t of Object.keys(got)) bus.on(t, (e) => got[t].push(String(e.n)));
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    relay.accept(live()[0]);
    relay.publish("api2_chat_message", "7", { n: 1 });
    bus.idle(true);
    relay.accept(live()[0]);
    return { bus, relay, got };
  }

  it("idle: one money-scope stream, sales arrive at once, new messages are not sent; waking replays the rest, no sale twice", async () => {
    const { bus, relay, got } = await idleOn();
    expect(live().map((e) => e.url)).toEqual(["/events?scope=money&lease=1&last_event_id=e1.1"]);
    expect(bus.isPaused()).toBe(true);
    relay.publish("api2_chat_message", "7", { n: 2 });
    relay.publish("toasts", "7", sale(3));
    relay.publish("purchase_notified", "7", { n: 4, purchase_notified: { notif_id: "p4", fan_id: 9 } });
    relay.publish("toasts", "7", { n: 6, toasts: [{ id: 6, type: "subscribed" }] });
    vi.advanceTimersByTime(APPLY_WINDOW_MS);
    expect(got).toEqual({ toasts: ["3", "6"], purchase_notified: ["4"], api2_chat_message: ["1"], resync: [] });

    bus.idle(false);
    expect(live().map((e) => e.url)).toEqual(["/events?scope=all&lease=1&last_event_id=e1.1"]);
    relay.accept(live()[0]);
    relay.publish("toasts", "7", sale(5));
    vi.advanceTimersByTime(APPLY_WINDOW_MS);
    expect(got).toEqual({ toasts: ["3", "6", "5"], purchase_notified: ["4"], api2_chat_message: ["1", "2"], resync: [] });
    expect(bus.isPaused()).toBe(false);
  });

  it("a sale sent before the idle stream opened replays to it once, and is not shown again on waking", async () => {
    const relay = fakeRelay("e1");
    const { eventBus: bus } = await import("./events");
    const got: string[] = [];
    bus.on("toasts", (e) => got.push(String(e.n)));
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    relay.accept(live()[0]);
    relay.publish("api2_chat_message", "7", { n: 1 });
    bus.idle(true);
    relay.publish("toasts", "7", sale(2));
    relay.accept(live()[0]);
    bus.idle(false);
    relay.accept(live()[0]);
    vi.advanceTimersByTime(APPLY_WINDOW_MS);
    expect(got).toEqual(["2"]);
  });

  it("dead stream while idle: reopened on the money scope by the stale rule, sales sent meanwhile replay once", async () => {
    const { bus, relay, got } = await idleOn();
    const dead = live()[0];
    dead.readyState = 0;
    relay.publish("toasts", "7", sale(3));
    relay.publish("api2_chat_message", "7", { n: 4 });
    vi.advanceTimersByTime(STALE_MS + 10_000);
    const fresh = live().filter((e) => e !== dead);
    expect(fresh.map((e) => e.url)).toEqual(["/events?scope=money&lease=1&last_event_id=e1.1"]);
    relay.accept(fresh[0]);
    vi.advanceTimersByTime(APPLY_WINDOW_MS);
    expect(got.toasts).toEqual(["3"]);
    expect(got.api2_chat_message).toEqual(["1"]);
    expect(bus.isPaused()).toBe(true);
  });
});

describe("eventBus Creator switch", () => {
  async function onModel10() {
    const relay = fakeRelay("e1", { accounts: ["10", "20"] });
    const { eventBus: bus } = await import("./events");
    const got: Record<string, string[]> = { toasts: [], api2_chat_message: [], chat_bumped: [], resync: [] };
    for (const t of Object.keys(got)) bus.on(t, (e) => got[t].push(String(e.n)));
    bus.setScope("model:10");
    vi.advanceTimersByTime(50);
    relay.accept(FakeEventSource.all[0]);
    return { bus, relay, got };
  }

  it("a money frame sent while the new scope's stream is still opening is delivered once", async () => {
    const { bus, relay, got } = await onModel10();
    relay.publish("toasts", "20", moneyToast(1));
    bus.setScope("model:20");
    relay.publish("toasts", "20", moneyToast(2));
    vi.advanceTimersByTime(50);
    relay.publish("toasts", "20", moneyToast(3));
    relay.accept(live()[0]);
    relay.publish("toasts", "20", moneyToast(4));
    vi.advanceTimersByTime(APPLY_WINDOW_MS);
    expect(live().map((e) => e.url)).toEqual(["/events?scope=model%3A20&lease=1&last_event_id=e1.2"]);
    expect(got.toasts).toEqual(["1", "2", "3", "4"]);
  });

  it("no frame is applied twice across switches: what the old scope showed is not replayed", async () => {
    const { bus, relay, got } = await onModel10();
    relay.publish("api2_chat_message", "10", { n: 1 });
    relay.publish("toasts", "20", moneyToast(2));
    relay.publish("api2_chat_message", "20", { n: 3 });
    relay.publish("chat_bumped", "10", { n: 4 });
    for (const scope of ["model:20", "model:10", "model:20"] as const) {
      bus.setScope(scope);
      vi.advanceTimersByTime(50);
      relay.accept(live()[0]);
      vi.advanceTimersByTime(APPLY_WINDOW_MS);
    }
    expect(Object.values(got).flatMap((ns) => ns.filter((n, i) => ns.indexOf(n) !== i))).toEqual([]);
    expect(got).toEqual({ toasts: ["2"], api2_chat_message: ["1", "3"], chat_bumped: ["4"], resync: [] });
  });

  it("a relay restart during the switch: its one resync, nothing replayed", async () => {
    const { bus, relay, got } = await onModel10();
    relay.publish("toasts", "20", moneyToast(1));
    bus.setScope("model:20");
    vi.advanceTimersByTime(50);
    const restarted = fakeRelay("e2", { accounts: ["10", "20"] });
    restarted.accept(live()[0]);
    restarted.publish("toasts", "20", moneyToast(2));
    vi.advanceTimersByTime(APPLY_WINDOW_MS);
    expect(got).toEqual({ toasts: ["1", "2"], api2_chat_message: [], chat_bumped: [], resync: ["undefined"] });
  });
});

describe("eventBus give-up (the shell hands `follow` the socket's readyState as it is then)", () => {
  it("socket CLOSED -> onerror -> after RETRY_MIN_MS reopens with last_event_id", async () => {
    const bus = await connected();
    const errs: unknown[] = [];
    bus.on("__error", (e) => errs.push(e));
    const es = FakeEventSource.all[0];
    es.emit("toasts", "e1.41");
    es.readyState = FakeEventSource.CLOSED;
    es.onerror!();
    expect(errs).toEqual([{ readyState: FakeEventSource.CLOSED }]);
    vi.advanceTimersByTime(RETRY_MIN_MS - 1);
    expect(FakeEventSource.all).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(FakeEventSource.all.map((e) => e.url)).toEqual(["/events?scope=all&lease=1", "/events?scope=all&lease=1&last_event_id=e1.41"]);
  });
});

describe("eventBus dead stream (open socket, no frames)", () => {
  it("no frame for STALE_MS: closes the silent socket and reopens with last_event_id; pings every 20 s never do", async () => {
    const bus = await connected();
    const es = FakeEventSource.all[0];
    es.onopen?.();
    es.emit("toasts", "e1.41");
    for (let i = 0; i < 30; i++) { vi.advanceTimersByTime(20_000); es.emit("ping", "", "{}"); }
    expect(FakeEventSource.all).toHaveLength(1);
    vi.advanceTimersByTime(STALE_MS + 5_000);
    expect(es.readyState).toBe(FakeEventSource.CLOSED);
    expect(live().map((e) => e.url)).toEqual(["/events?scope=all&lease=1&last_event_id=e1.41"]);
    expect(bus.isConnected()).toBe(false);
    live()[0].emit("toasts", "e1.42");
    expect(bus.isConnected()).toBe(true);
  });

  it("a socket stuck CONNECTING with no frames is reopened too", async () => {
    await connected();
    const es = FakeEventSource.all[0];
    es.emit("toasts", "e1.41");
    es.readyState = 0;
    vi.advanceTimersByTime(STALE_MS + 5_000);
    expect(es.readyState).toBe(FakeEventSource.CLOSED);
    expect(live().map((e) => e.url)).toEqual(["/events?scope=all&lease=1&last_event_id=e1.41"]);
  });

  it("setScope from the down callback: one socket on the new scope, opened by the restart from the cursor", async () => {
    const bus = await connected();
    FakeEventSource.all[0].onopen?.();
    FakeEventSource.all[0].emit("toasts", "e1.41");
    let switched = false;
    bus.onStateChange((up) => { if (!up && !switched) { switched = true; bus.setScope("model:7"); } });
    vi.advanceTimersByTime(STALE_MS + 5_000);
    vi.advanceTimersByTime(50);
    expect(FakeEventSource.all.filter((e) => e.url.includes("model")).map((e) => e.url))
      .toEqual(["/events?scope=model%3A7&lease=1&last_event_id=e1.41"]);
    expect(live()).toHaveLength(1);
  });
});

type Member = { id: string; type: string; data: Record<string, unknown> };
const dm = (n: number) => ({ api2_chat_message: { id: n }, __account_id: "7" });
const batchOf = (members: Member[]) => JSON.stringify(members);

describe("eventBus batch frames", () => {
  it("dispatches each member as its own event, in order, only to listeners of its type", async () => {
    const { eventBus } = await import("./events");
    const seen: [string, unknown][] = [];
    eventBus.on("api2_chat_message", (e, t) => seen.push([t, e]));
    eventBus.on("chat_typing", (e, t) => seen.push([t, e]));
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const typing = { chat_typing: { fan_id: 3 }, __account_id: "7" };
    const members: Member[] = [
      { id: "e1.1", type: "api2_chat_message", data: dm(1) },
      { id: "e1.2", type: "chat_typing", data: typing },
      { id: "e1.3", type: "chat_queue_update", data: { chat_queue_update: { id: 9 } } },
      { id: "e1.4", type: "api2_chat_message", data: dm(2) },
    ];
    FakeEventSource.all[0].emit("batch", "e1.4", batchOf(members));
    vi.advanceTimersByTime(1_000);
    expect(seen).toEqual([
      ["api2_chat_message", dm(1)],
      ["chat_typing", typing],
      ["api2_chat_message", dm(2)],
    ]);
    const single: [string, unknown][] = [];
    seen.length = 0;
    for (const m of members) FakeEventSource.all[0].emit(m.type, m.id, JSON.stringify(m.data));
    vi.advanceTimersByTime(1_000);
    single.push(...seen);
    expect(single).toEqual([
      ["api2_chat_message", dm(1)],
      ["chat_typing", typing],
      ["api2_chat_message", dm(2)],
    ]);
  });

  it("resumes from the batch frame's id (its last member's)", async () => {
    const bus = await connected();
    FakeEventSource.all[0].emit("batch", "e1.9", batchOf([
      { id: "e1.8", type: "toasts", data: { toasts: {} } },
      { id: "e1.9", type: "toasts", data: { toasts: {} } },
    ]));
    expect(bus.isConnected()).toBe(true);
    bus.idle(true);
    bus.idle(false);
    expect(live()[0].url).toBe("/events?scope=all&lease=1&last_event_id=e1.9");
  });

  it("a 50-event batch is one notify flush; 50 back-to-back single frames coalesce into one window", async () => {
    const { eventBus } = await import("./events");
    const { APPLY_WINDOW_MS } = await import("./eventBusReducer");
    const { QueryClient, QueryObserver, notifyManager } = await import("@tanstack/react-query");
    let flushes = 0;
    notifyManager.setScheduler((cb) => { flushes += 1; cb(); });
    const qc = new QueryClient();
    qc.setQueryData(["n"], 0);
    let renders = 0;
    const obs = new QueryObserver<number>(qc, { queryKey: ["n"], enabled: false });
    const off = obs.subscribe(notifyManager.batchCalls(() => { renders += 1; }));
    eventBus.on("api2_chat_message", () => qc.setQueryData<number>(["n"], (n) => (n ?? 0) + 1));
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = FakeEventSource.all[0];

    flushes = 0;
    es.emit("batch", "e1.50", batchOf(Array.from({ length: 50 }, (_, i) => (
      { id: `e1.${i + 1}`, type: "api2_chat_message", data: dm(i + 1) }))));
    vi.advanceTimersByTime(APPLY_WINDOW_MS);
    expect(qc.getQueryData(["n"])).toBe(50);
    expect(flushes).toBe(1);

    flushes = 0;
    for (let i = 0; i < 50; i++) es.emit("api2_chat_message", `e1.${51 + i}`, JSON.stringify(dm(51 + i)));
    vi.advanceTimersByTime(APPLY_WINDOW_MS);
    expect(qc.getQueryData(["n"])).toBe(100);
    expect(flushes).toBe(1);
    expect(renders).toBeGreaterThan(0);
    off();
    notifyManager.setScheduler((cb) => setTimeout(cb, 0));
  });

  it("a relay send stamp `__st` changes no dispatch: single, batch and resync frames", async () => {
    const { eventBus } = await import("./events");
    const seen: [string, Record<string, unknown>][] = [];
    for (const t of ["api2_chat_message", "chat_typing", "resync"]) {
      eventBus.on(t, (e, type) => seen.push([type, Object.fromEntries(Object.entries(e).filter(([k]) => k !== "__st"))]));
    }
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = FakeEventSource.all[0];
    const typing = { chat_typing: { fan_id: 3 }, __account_id: "7" };
    const send = (st: (d: Record<string, unknown>) => Record<string, unknown>) => {
      seen.length = 0;
      es.emit("api2_chat_message", "e1.1", JSON.stringify(st(dm(1))));
      es.emit("batch", "e1.3", batchOf([
        { id: "e1.2", type: "chat_typing", data: st(typing) },
        { id: "e1.3", type: "api2_chat_message", data: st(dm(2)) },
      ]));
      es.emit("resync", "", JSON.stringify(st({})));
      es.emit("resync", "", JSON.stringify(st({ accounts: ["7"], cell: "s02", data_gen: 3 })));
      vi.advanceTimersByTime(1_000);
      return [...seen];
    };
    const plain = send((d) => d);
    const stamped = send((d) => ({ ...d, __st: 1_800_000_000_000 }));
    expect(stamped).toEqual(plain);
    expect(plain.map(([t]) => t)).toEqual(["api2_chat_message", "chat_typing", "api2_chat_message", "resync", "resync"]);
    expect(Array.isArray(stamped[3][1].accounts)).toBe(false);
  });

  it("ignores a malformed batch", async () => {
    const { eventBus } = await import("./events");
    const fn = vi.fn();
    eventBus.on("toasts", fn);
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    FakeEventSource.all[0].emit("batch", "e1.1", "not json");
    FakeEventSource.all[0].emit("batch", "e1.2", "{}");
    expect(fn).not.toHaveBeenCalled();
  });
});

describe("eventBus adaptive apply", () => {
  const FRAME_MS = 16;
  async function inbox() {
    const { eventBus } = await import("./events");
    const { APPLY_WINDOW_MS, HOT_EVENTS_PER_S } = await import("./eventBusReducer");
    const { QueryClient, QueryObserver, notifyManager } = await import("@tanstack/react-query");
    let renders = 0;
    notifyManager.setScheduler((cb) => { renders += 1; cb(); });
    const qc = new QueryClient();
    qc.setQueryData<number[]>(["chats"], []);
    const obs = new QueryObserver<number[]>(qc, { queryKey: ["chats"], enabled: false });
    const off = obs.subscribe(notifyManager.batchCalls(() => {}));
    renders = 0;
    const order: number[] = [];
    eventBus.on("api2_chat_message", (e) => {
      const fan = (e as { fan: number }).fan;
      order.push((e as { n: number }).n);
      qc.setQueryData<number[]>(["chats"], (l = []) => [fan, ...l.filter((f) => f !== fan)]);
    });
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = FakeEventSource.all[0];
    const send = (n: number) => es.emit("api2_chat_message", `e1.${n}`, JSON.stringify({ n, fan: (n * 7) % 37 }));
    const done = () => { off(); notifyManager.setScheduler((cb) => setTimeout(cb, 0)); };
    return { qc, es, send, order, renders: () => renders, done, APPLY_WINDOW_MS, HOT_EVENTS_PER_S };
  }

  function oneByOne() {
    let l: number[] = [];
    for (let n = 1; n <= 100; n++) { const fan = (n * 7) % 37; l = [fan, ...l.filter((f) => f !== fan)]; }
    return l;
  }

  it("a quiet stream applies each event the moment it lands", async () => {
    const t = await inbox();
    for (let n = 1; n <= 5; n++) {
      t.send(n);
      expect(t.order).toHaveLength(n);
      vi.advanceTimersByTime(1_000);
    }
    expect(t.renders()).toBe(5);
    t.done();
  });

  it("a burst of 100 DMs renders at most once per frame, same final list, same order", async () => {
    const t = await inbox();
    const spanMs = 100;
    for (let n = 1; n <= 100; n++) {
      t.send(n);
      vi.advanceTimersByTime(spanMs / 100);
    }
    vi.advanceTimersByTime(FRAME_MS);
    expect(t.order).toHaveLength(100);
    expect(t.renders()).toBeLessThanOrEqual(Math.ceil(spanMs / FRAME_MS) + 1 + t.HOT_EVENTS_PER_S);
    expect(t.renders()).toBeLessThan(100);
    expect(t.qc.getQueryData(["chats"])).toEqual(oneByOne());
    expect(t.order).toEqual(Array.from({ length: 100 }, (_, i) => i + 1));
    t.done();
  });

  it("a hot DM waits at most one frame, not a fixed window", async () => {
    const t = await inbox();
    for (let n = 1; n <= 10; n++) t.send(n);
    expect(t.order.length).toBeLessThan(10);
    vi.advanceTimersByTime(FRAME_MS);
    expect(t.order).toHaveLength(10);
    t.done();
  });

  it("where frames do not run (hidden tab) the queue flushes after APPLY_WINDOW_MS", async () => {
    vi.stubGlobal("requestAnimationFrame", () => 1);
    vi.stubGlobal("cancelAnimationFrame", () => {});
    try {
      const t = await inbox();
      for (let n = 1; n <= 10; n++) t.send(n);
      vi.advanceTimersByTime(t.APPLY_WINDOW_MS - 1);
      expect(t.order.length).toBeLessThan(10);
      vi.advanceTimersByTime(1);
      expect(t.order).toHaveLength(10);
      t.done();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("whichever of the flush's two timers fires first cancels the other", async () => {
    const frames = new Map<number, FrameRequestCallback>();
    let nextFrame = 0;
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => { frames.set(++nextFrame, cb); return nextFrame; });
    vi.stubGlobal("cancelAnimationFrame", (h: number) => { frames.delete(h); });
    const t = await inbox();
    for (let round = 1; round <= 3; round++) {
      for (let n = 1; n <= 10; n++) t.send(round * 100 + n);
      vi.advanceTimersByTime(t.APPLY_WINDOW_MS);
    }
    expect(t.order).toHaveLength(30);
    expect(frames.size).toBe(0);
    const idle = vi.getTimerCount();
    for (let n = 1; n <= 10; n++) t.send(400 + n);
    expect(vi.getTimerCount()).toBe(idle + 1);
    const [[, cb]] = [...frames];
    cb(0);
    expect(t.order).toHaveLength(40);
    expect(vi.getTimerCount()).toBe(idle);
    t.done();
  });

  it("nothing waits longer than one window, and a scope change flushes first", async () => {
    const t = await inbox();
    for (let n = 1; n <= 10; n++) t.send(n);
    expect(t.order.length).toBeLessThanOrEqual(t.HOT_EVENTS_PER_S);
    const { eventBus } = await import("./events");
    eventBus.setScope("model:7");
    vi.advanceTimersByTime(50);
    expect(t.order).toHaveLength(10);
    t.done();
  });
});

describe("eventBus ping", () => {
  const ping = (data: unknown) => JSON.stringify(data);

  it("a ping carrying `fresh` reaches `ping` listeners once, as it came; it keeps the stream fresh", async () => {
    const { eventBus } = await import("./events");
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const seen: [string, unknown][] = [];
    eventBus.on("ping", (e, t) => seen.push([t, e]));
    const es = FakeEventSource.all[0];
    es.onopen?.();
    vi.advanceTimersByTime(40_000);
    es.emit("ping", "", ping({ ts: 1700000000.5, fresh: { a1: 9_000 } }));
    vi.advanceTimersByTime(1_000);
    expect(seen).toEqual([["ping", { ts: 1700000000.5, fresh: { a1: 9_000 } }]]);
    expect(eventBus.isConnected()).toBe(true);
  });

  it("today's ping (Knob off, no `fresh`) dispatches nothing and still keeps the stream fresh", async () => {
    const { eventBus } = await import("./events");
    const seen: unknown[] = [];
    eventBus.on("ping", (e) => seen.push(e));
    eventBus.on("*", (e) => seen.push(e));
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = FakeEventSource.all[0];
    es.onopen?.();
    vi.advanceTimersByTime(40_000);
    es.emit("ping", "", ping({ ts: 1700000000.5 }));
    es.emit("ping", "", "not json");
    vi.advanceTimersByTime(1_000);
    expect(seen).toEqual([]);
    expect(eventBus.isConnected()).toBe(true);
  });

  it("with no `ping` listener a `fresh` ping dispatches nothing", async () => {
    const { eventBus } = await import("./events");
    const seen: unknown[] = [];
    eventBus.on("*", (e) => seen.push(e));
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    FakeEventSource.all[0].emit("ping", "", ping({ ts: 1, fresh: { a1: 9_000 } }));
    vi.advanceTimersByTime(1_000);
    expect(seen).toEqual([]);
  });
});

describe("eventBus head id (the relay names its newest id at open and with every idle ping)", () => {
  it("a window that opens and reconnects 1 s later sends the open's head id as its cursor", async () => {
    const relay = fakeRelay("e1", { accounts: ["10", "20"] });
    for (const n of [1, 2, 3]) relay.publish("api2_chat_message", "20", { n });
    const { eventBus: bus } = await import("./events");
    bus.on("api2_chat_message", () => {});
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    live()[0].onopen?.();
    relay.accept(live()[0]);
    vi.advanceTimersByTime(1_000);
    bus.idle(true);
    bus.idle(false);
    expect(live().map((e) => e.url)).toEqual(["/events?scope=all&lease=1&last_event_id=e1.3"]);
  });

  it("a ping without its own id moves nothing: EventSource's repeated lastEventId is not a position", async () => {
    const { eventBus: bus } = await import("./events");
    bus.on("toasts", () => {});
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = live()[0];
    es.emit("ping", "e1.7", JSON.stringify({ id: "e1.7" }));
    es.emit("ping", "e1.7", JSON.stringify({ ts: 1 }));
    es.emit("ping", "e1.9", JSON.stringify({ ts: 1 }));
    bus.idle(true);
    bus.idle(false);
    expect(live()[0].url).toBe("/events?scope=all&lease=1&last_event_id=e1.7");
  });

  it("a frame with no id line (EventSource repeats the last id) does not keep an old cursor fresh: a switch 46 s on opens fresh", async () => {
    const { eventBus: bus } = await import("./events");
    bus.on("toasts", () => {});
    bus.on("chat_typing", () => {});
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = live()[0];
    es.onopen?.();
    es.emit("toasts", "e1.1");
    for (let i = 0; i < 9; i++) {
      vi.advanceTimersByTime(5_000);
      es.emit("chat_typing", "e1.1");
    }
    vi.advanceTimersByTime(1_000);
    bus.setScope("model:7");
    vi.advanceTimersByTime(50);
    expect(live().map((e) => e.url)).toEqual(["/events?scope=model%3A7&lease=1"]);
  });

  it("the head frame and an id-carrying ping use the old `ping` type: every listener (old builds' too) sees nothing new", async () => {
    const { eventBus: bus } = await import("./events");
    const seen: [string, unknown][] = [];
    for (const t of ["*", "resync", "__error", "toasts"]) bus.on(t, (e, raw) => seen.push([raw, e]));
    bus.on("ping", (e, raw) => seen.push([raw, e]));
    bus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = live()[0];
    es.onopen?.();
    es.emit("ping", "e1.3", JSON.stringify({ id: "e1.3" }));
    es.emit("ping", "e1.3", JSON.stringify({ ts: 1, id: "e1.3", __st: 1000 }));
    es.emit("ping", "e1.4", JSON.stringify({ ts: 2, fresh: { a1: 9 }, id: "e1.4", __st: 2000 }));
    vi.advanceTimersByTime(1_000);
    const fresh = { ts: 2, fresh: { a1: 9 }, id: "e1.4", __st: 2000 };
    expect(seen).toEqual([["ping", fresh], ["ping", fresh]]);
    expect(FakeEventSource.all).toHaveLength(1);
    expect(bus.isConnected()).toBe(true);
  });
});

describe("eventBus ping: the Relay's clock (phase-03, Which clock)", () => {
  const T = 1_800_000_000_000;
  const MIN = 60_000;
  const ping = (data: unknown) => JSON.stringify(data);

  async function open() {
    vi.setSystemTime(T);
    const { eventBus } = await import("./events");
    const ageClock = await import("./ageClock");
    eventBus.on("creator_refreshed", () => {});
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = FakeEventSource.all[0];
    es.onopen?.();
    return { ageClock, es };
  }

  it("a ping sets the offset: tab clock minus the ping's `ts` (today's ping too, no `fresh`)", async () => {
    const { ageClock, es } = await open();
    expect(ageClock.relayOffset()).toBe(0);
    es.emit("ping", "", ping({ ts: (Date.now() - 5 * MIN) / 1000 }));
    expect(ageClock.relayOffset()).toBe(5 * MIN);
    es.emit("ping", "", ping({ ts: (Date.now() + 2 * MIN) / 1000, fresh: { a1: 9_000 } }));
    expect(ageClock.relayOffset()).toBe(-2 * MIN);
    es.emit("ping", "", ping({ ts: (Date.now() - 3 * MIN) / 1000, __st: Date.now() - 3 * MIN }));
    expect(ageClock.relayOffset()).toBe(3 * MIN);
  });

  it("a ping with no `ts` or not JSON leaves it", async () => {
    const { ageClock, es } = await open();
    es.emit("ping", "", ping({ ts: (Date.now() - 5 * MIN) / 1000 }));
    es.emit("ping", "", ping({ fresh: {} }));
    es.emit("ping", "", "not json");
    expect(ageClock.relayOffset()).toBe(5 * MIN);
  });

  it("a replayed envelope's `now` never moves it, before or after a ping (single or batched)", async () => {
    const { ageClock, es } = await open();
    const old = { creator_refreshed: { account_id: "a", now: T - 30 * MIN }, now: T - 30 * MIN };
    es.emit("creator_refreshed", "e1.1", JSON.stringify(old));
    es.emit("batch", "e1.2", JSON.stringify([{ id: "e1.2", type: "creator_refreshed", data: old }]));
    vi.advanceTimersByTime(1_000);
    expect(ageClock.relayOffset()).toBe(0);
    es.emit("ping", "", ping({ ts: (Date.now() - 1 * MIN) / 1000 }));
    es.emit("creator_refreshed", "e1.3", JSON.stringify(old));
    vi.advanceTimersByTime(1_000);
    expect(ageClock.relayOffset()).toBe(1 * MIN);
  });
});

describe("eventBus arrival stamp per stream (dm.row / dm.bubble)", () => {
  const T = 1_800_000_000_000;

  it("live frames get excessMs over the stream's fastest on the monotonic clock; replayed frames get none", async () => {
    vi.setSystemTime(T);
    const { eventBus } = await import("./events");
    const { arrivalOf } = await import("./streamExcess");
    const seen: Record<string, unknown>[] = [];
    eventBus.on("api2_chat_message", (e) => seen.push(e));
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = FakeEventSource.all[0];
    const at = (st?: number) => JSON.stringify({ __account_id: "7", ...(st !== undefined && { __st: st }) });
    es.emit("ping", "", JSON.stringify({ ts: (T + 1_000) / 1000, __st: T + 1_000 }));
    es.emit("api2_chat_message", "e1.1", at(T + 500));
    es.emit("api2_chat_message", "e1.2", at(T + 1_000));
    vi.advanceTimersByTime(300);
    vi.setSystemTime(T - 3_600_000);
    es.emit("api2_chat_message", "e1.3", at(T + 1_100));
    es.emit("api2_chat_message", "e1.4", at());
    vi.advanceTimersByTime(1_000);
    expect(seen.map((e) => arrivalOf(e)?.excessMs)).toEqual([undefined, 0, 200, null]);
  });
});

describe("NIZ count guard: deadline stale timer and no hidden rAF", () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it("healthy 20 s pings use no 5 s polling setInterval, and hidden hot bursts schedule 0 rAFs", async () => {
    const intervalSpy = vi.spyOn(globalThis, "setInterval");
    const rafSpy = vi.fn(() => 1);
    vi.stubGlobal("requestAnimationFrame", rafSpy);
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");

    const { eventBus } = await import("./events");
    const seen: unknown[] = [];
    eventBus.on("api2_chat_message", (e) => seen.push(e));
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = FakeEventSource.all[0];
    es.onopen?.();
    for (let i = 0; i < 4; i++) {
      vi.advanceTimersByTime(20_000);
      es.emit("ping", "", "{}");
    }
    expect(intervalSpy).not.toHaveBeenCalled();

    for (let i = 1; i <= 5; i++) {
      es.emit("api2_chat_message", `e1.${i}`, JSON.stringify({ id: i }));
    }
    expect(rafSpy).not.toHaveBeenCalled();
    vi.advanceTimersByTime(APPLY_WINDOW_MS + 10);
    expect(seen).toHaveLength(5);
    eventBus.unwatch();
  });

  it("reopens a dead legacy SSE socket within 20 s after device sleep (wall clock jump with frozen timers) while keeping grace", async () => {
    let vis: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => vis);

    const { eventBus } = await import("./events");
    eventBus.on("api2_chat_message", () => {});
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = FakeEventSource.all[0];
    es.onopen?.();
    es.emit("ping", "e1.1", JSON.stringify({ id: "e1.1" }));
    expect(FakeEventSource.all).toHaveLength(1);

    vis = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    vi.setSystemTime(Date.now() + 2 * 3_600_000);
    vis = "visible";
    document.dispatchEvent(new Event("visibilitychange"));

    vi.advanceTimersByTime(1_000);
    expect(FakeEventSource.all).toHaveLength(1);
    vi.advanceTimersByTime(19_000);
    expect(FakeEventSource.all).toHaveLength(2);
    expect(FakeEventSource.all[1].url).toContain("last_event_id=e1.1");
    eventBus.unwatch();
  });

  it("reopens a dead SSE socket within 26 s after device sleep even with no visibilitychange or online event", async () => {
    const { eventBus } = await import("./events");
    eventBus.on("api2_chat_message", () => {});
    eventBus.setScope("all");
    vi.advanceTimersByTime(50);
    const es = FakeEventSource.all[0];
    es.onopen?.();
    es.emit("ping", "e1.1", JSON.stringify({ id: "e1.1" }));
    expect(FakeEventSource.all).toHaveLength(1);

    vi.setSystemTime(Date.now() + 2 * 3_600_000);
    vi.advanceTimersByTime(26_000);
    expect(FakeEventSource.all).toHaveLength(2);
    expect(FakeEventSource.all[1].url).toContain("last_event_id=e1.1");
    eventBus.unwatch();
  });

  it("does not throw when EventSource is undefined and a deferred open fires", async () => {
    vi.stubGlobal("EventSource", undefined);
    const { eventBus } = await import("./events");
    eventBus.setScope("all");
    expect(() => vi.advanceTimersByTime(100)).not.toThrow();
    eventBus.unwatch();
  });
});
