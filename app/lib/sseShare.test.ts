import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { APPLY_WINDOW_MS } from "./eventBusReducer";
import {
  filterSseEvents,
  FOLLOWER_TIMEOUT_MS,
  HIDDEN_STEAL_DELAY_MS,
  matchesSseScope,
  unionSseScopes,
} from "./sseShare";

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

type LockOpts = { signal?: AbortSignal; steal?: boolean };
type LockCb = (lock: { name: string }) => Promise<void>;

interface HeldLock {
  rejectOuter: (err: unknown) => void;
  broken: boolean;
}

class FakeLocks {
  private held = new Map<string, HeldLock>();
  private queue = new Map<string, { grant: () => void; reject: (err: unknown) => void }[]>();
  stealCalls: string[] = [];

  request = (name: string, optsOrCb: LockOpts | LockCb, maybeCb?: LockCb): Promise<void> => {
    const opts: LockOpts = typeof optsOrCb === "function" ? {} : optsOrCb;
    const cb: LockCb = typeof optsOrCb === "function" ? optsOrCb : maybeCb!;

    if (opts.steal) {
      this.stealCalls.push(name);
      const prev = this.held.get(name);
      if (prev) {
        prev.broken = true;
        this.held.delete(name);
        prev.rejectOuter(new DOMException("Lock broken by steal", "AbortError"));
      }
      return this.runHolder(name, cb);
    }

    if (opts.signal?.aborted) {
      return Promise.reject(new DOMException("Aborted", "AbortError"));
    }

    if (!this.held.has(name)) {
      return this.runHolder(name, cb);
    }

    return new Promise<void>((resolve, reject) => {
      const q = this.queue.get(name) ?? [];
      const entry = {
        grant: () => {
          opts.signal?.removeEventListener("abort", onAbort);
          this.runHolder(name, cb).then(resolve, reject);
        },
        reject,
      };
      const onAbort = () => {
        const list = this.queue.get(name);
        if (list) {
          const i = list.indexOf(entry);
          if (i >= 0) list.splice(i, 1);
        }
        reject(new DOMException("Aborted", "AbortError"));
      };
      opts.signal?.addEventListener("abort", onAbort, { once: true });
      q.push(entry);
      this.queue.set(name, q);
    });
  };

  private runHolder(name: string, cb: LockCb): Promise<void> {
    return new Promise<void>((resolve, reject) => {
      const holder: HeldLock = { rejectOuter: reject, broken: false };
      this.held.set(name, holder);
      Promise.resolve()
        .then(() => cb({ name }))
        .then(
          () => {
            if (!holder.broken && this.held.get(name) === holder) {
              this.held.delete(name);
              this.queue.get(name)?.shift()?.grant();
            }
            if (!holder.broken) resolve();
          },
          (err) => {
            if (!holder.broken && this.held.get(name) === holder) {
              this.held.delete(name);
              this.queue.get(name)?.shift()?.grant();
            }
            if (!holder.broken) reject(err);
          },
        );
    });
  }
}

describe("sseShare pure scope helpers", () => {
  it("unions identical scopes and promotes distinct model scopes to all", () => {
    expect(unionSseScopes(["model:a"])).toBe("model:a");
    expect(unionSseScopes(["model:a", "model:a"])).toBe("model:a");
    expect(unionSseScopes(["model:a", "model:b"])).toBe("all");
    expect(unionSseScopes(["model:a", "all"])).toBe("all");
    expect(unionSseScopes(["money", "money"])).toBe("money");
  });

  it("filters events by scope and idle state", () => {
    expect(matchesSseScope("model:a", "api2_chat_message", { __account_id: "a" })).toBe(true);
    expect(matchesSseScope("model:a", "api2_chat_message", { __account_id: "b" })).toBe(false);
    expect(matchesSseScope("model:a", "resync", {})).toBe(true);
    expect(filterSseEvents([
      ["api2_chat_message", { __account_id: "a", api2_chat_message: { id: 1 } }],
      ["purchase_notified", { __account_id: "a", purchase_notified: { notif_id: "p1" } }],
      ["purchase_notified", { __account_id: "b", purchase_notified: { notif_id: "p2" } }],
    ], "model:a", true)).toHaveLength(1);
  });
});

describe("eventBus multi-window shared SSE leader", () => {
  interface TabCtx {
    events: typeof import("./events");
    identity: typeof import("./perfIdentity");
    reset: typeof import("./identityReset");
  }
  const opened: TabCtx[] = [];
  let locks: FakeLocks;

  async function openTab(userId: string | null = "u1", impersonator: string | null = null): Promise<TabCtx> {
    vi.resetModules();
    const identity = await import("./perfIdentity");
    if (userId) identity.setPerfIdentity("user", userId, impersonator);
    const reset = await import("./identityReset");
    const events = await import("./events");
    const ctx = { events, identity, reset };
    opened.push(ctx);
    return ctx;
  }

  const live = () => FakeEventSource.all.filter((e) => e.readyState === FakeEventSource.OPEN);
  const tick = async (ms = 80) => {
    for (let i = 0; i < 6; i++) await Promise.resolve();
    await new Promise((r) => setImmediate(r));
    vi.advanceTimersByTime(ms);
    for (let i = 0; i < 6; i++) await Promise.resolve();
    await new Promise((r) => setImmediate(r));
    for (let i = 0; i < 6; i++) await Promise.resolve();
  };

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(Date.UTC(2026, 11, 13, 12, 0, 0));
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    FakeEventSource.all = [];
    vi.stubGlobal("EventSource", FakeEventSource);
    locks = new FakeLocks();
    Object.defineProperty(navigator, "locks", { value: locks, configurable: true });
  });

  afterEach(() => {
    while (opened.length) {
      const ctx = opened.pop()!;
      ctx.events.eventBus.unwatch();
      ctx.identity.setPerfIdentity("user", null);
      ctx.identity.setPerfIdentity("chatter", null);
    }
    delete (navigator as { locks?: unknown }).locks;
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("shares one EventSource across 3 tabs of the same principal and fails over with one local resync", async () => {
    const t1 = await openTab("u1");
    const t2 = await openTab("u1");
    const t3 = await openTab("u1");

    const got1: string[] = [];
    const got2: string[] = [];
    const got3: string[] = [];
    let resync2 = 0;
    t1.events.eventBus.on("api2_chat_message", (e) => got1.push(String(e.__account_id)));
    t2.events.eventBus.on("api2_chat_message", (e) => got2.push(String(e.__account_id)));
    t2.events.eventBus.on("resync", () => { resync2 += 1; });
    t3.events.eventBus.on("api2_chat_message", (e) => got3.push(String(e.__account_id)));

    t1.events.eventBus.setScope("model:A");
    await tick(80);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("scope=model%3AA");
    live()[0].onopen?.();

    t2.events.eventBus.setScope("model:B");
    t3.events.eventBus.setScope("model:C");
    await tick(100);
    await tick(100);

    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("scope=all");
    live()[0].onopen?.();
    live()[0].emit("ping", "e1.9", JSON.stringify({ id: "e1.9", ts: Date.now() / 1000 }));
    await tick(20);

    expect(t1.events.eventBus.isConnected()).toBe(true);
    expect(t2.events.eventBus.isConnected()).toBe(true);
    expect(t3.events.eventBus.isConnected()).toBe(true);

    live()[0].emit("api2_chat_message", "e1.10", JSON.stringify({ __account_id: "A", n: 1 }));
    live()[0].emit("api2_chat_message", "e1.11", JSON.stringify({ __account_id: "B", n: 2 }));
    live()[0].emit("api2_chat_message", "e1.12", JSON.stringify({ __account_id: "C", n: 3 }));
    await tick(APPLY_WINDOW_MS + 20);

    expect(got1).toEqual(["A"]);
    expect(got2).toEqual(["B"]);
    expect(got3).toEqual(["C"]);

    t1.events.eventBus.unwatch();
    await tick(120);
    await tick(120);

    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("scope=all");
    expect(live()[0].url).toContain("last_event_id=e1.12");

    expect(resync2).toBe(0);
    live()[0].onopen?.();
    await tick(20);
    expect(resync2).toBe(1);

    live()[0].emit("api2_chat_message", "e1.13", JSON.stringify({ __account_id: "C", n: 4 }));
    await tick(APPLY_WINDOW_MS + 20);
    expect(got3).toEqual(["C", "C"]);
  });

  it("isolates distinct principals and impersonation overlays so user 1 events never leak to user 2", async () => {
    const tabB = await openTab("u1");
    const tabA = await openTab("u1");

    const gotA: string[] = [];
    const gotB: string[] = [];
    tabB.events.eventBus.on("api2_chat_message", (e) => gotB.push(String(e.n)));
    tabA.events.eventBus.on("api2_chat_message", (e) => gotA.push(String(e.n)));

    tabB.events.eventBus.setScope("all");
    await tick(80);
    const sockB = live()[0];
    sockB.onopen?.();

    tabA.events.eventBus.setScope("all");
    await tick(100);
    expect(live()).toHaveLength(1);

    tabA.reset.runIdentityResets();
    tabA.identity.setPerfIdentity("user", "u2");
    await tick(100);

    expect(live()).toHaveLength(2);
    sockB.emit("api2_chat_message", "e1.20", JSON.stringify({ __account_id: "A", n: "secret-u1" }));
    await tick(APPLY_WINDOW_MS + 20);
    expect(gotB).toEqual(["secret-u1"]);
    expect(gotA).toEqual([]);

    const tabImp = await openTab("u2", "u1");
    const gotImp: string[] = [];
    tabImp.events.eventBus.on("api2_chat_message", (e) => gotImp.push(String(e.n)));
    tabImp.events.eventBus.setScope("all");
    await tick(100);
    expect(live()).toHaveLength(3);
    sockB.emit("api2_chat_message", "e1.21", JSON.stringify({ __account_id: "A", n: "secret-u1-again" }));
    await tick(APPLY_WINDOW_MS + 20);
    expect(gotImp).toEqual([]);
  });

  it("steals leadership when leader is hidden or frozen, demoting old leader on AbortError and re-queuing it as follower", async () => {
    const t1 = await openTab("u1");
    const t2 = await openTab("u1");

    const got1: string[] = [];
    const got2: string[] = [];
    t1.events.eventBus.on("api2_chat_message", (e) => got1.push(String(e.n)));
    t2.events.eventBus.on("api2_chat_message", (e) => got2.push(String(e.n)));

    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();
    sock1.emit("ping", "e1.30", JSON.stringify({ id: "e1.30", ts: Date.now() / 1000 }));
    await tick(20);

    t2.events.eventBus.setScope("all");
    await tick(100);
    expect(live()).toHaveLength(1);

    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    await tick(HIDDEN_STEAL_DELAY_MS + 50);
    await tick(80);

    expect(locks.stealCalls.length).toBeGreaterThanOrEqual(1);
    expect(sock1.readyState).toBe(FakeEventSource.CLOSED);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("last_event_id=e1.30");

    live()[0].onopen?.();
    live()[0].emit("api2_chat_message", "e1.31", JSON.stringify({ __account_id: "A", n: "from-t2" }));
    await tick(APPLY_WINDOW_MS + 20);
    expect(got1).toEqual(["from-t2"]);
    expect(got2).toEqual(["from-t2"]);

    const t3 = await openTab("u1");
    t3.events.eventBus.setScope("all");
    await tick(100);
    const stealsBefore = locks.stealCalls.length;
    const origPost = BroadcastChannel.prototype.postMessage;
    vi.spyOn(BroadcastChannel.prototype, "postMessage").mockImplementation(function (this: BroadcastChannel, msg: unknown) {
      if ((msg as { type?: string })?.type === "hb") return;
      return origPost.call(this, msg);
    });
    await tick(FOLLOWER_TIMEOUT_MS + 100);
    await tick(80);
    expect(locks.stealCalls.length).toBeGreaterThan(stealsBefore);
    expect(live()).toHaveLength(1);
  });

  it("broadcasts ping cursor, never broadcasts cursor covering still-buffered frames, and adopts fresh remote cursor on takeover", async () => {
    const t1 = await openTab("u1");
    const t2 = await openTab("u1");

    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();

    t2.events.eventBus.setScope("all");
    await tick(100);
    expect(live()).toHaveLength(1);

    sock1.emit("ping", "e1.50", JSON.stringify({ id: "e1.50", ts: Date.now() / 1000 }));
    await tick(20);

    t1.events.eventBus.on("api2_chat_message", () => {});
    t2.events.eventBus.on("api2_chat_message", () => {});
    sock1.emit("api2_chat_message", "e1.51", JSON.stringify({ __account_id: "A", n: 1 }));
    sock1.emit("api2_chat_message", "e1.52", JSON.stringify({ __account_id: "A", n: 2 }));
    sock1.emit("api2_chat_message", "e1.53", JSON.stringify({ __account_id: "A", n: 3 }));
    await new Promise((r) => setImmediate(r));
    t1.events.eventBus.unwatch();
    await tick(120);

    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("last_event_id=e1.52");
    expect(live()[0].url).not.toContain("e1.53");
  });

  it("recreates the share peer on pageshow persisted after bfcache pagehide", async () => {
    const t1 = await openTab("u1");
    t1.events.eventBus.setScope("model:A");
    await tick(80);
    expect(live()).toHaveLength(1);
    const firstSock = live()[0];

    window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true }));
    await tick(20);

    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    await tick(120);

    expect(firstSock.readyState).toBe(FakeEventSource.CLOSED);
    expect(live()).toHaveLength(1);
    expect(live()[0]).not.toBe(firstSock);
  });

  it("cancels pending Stream After timers on unwatch so disposed streams do not open late sockets", async () => {
    delete (navigator as { locks?: unknown }).locks;
    const t = await openTab(null);
    t.events.eventBus.setScope("model:A");
    t.events.eventBus.unwatch();
    await tick(200);
    expect(FakeEventSource.all).toHaveLength(0);
  });
});
