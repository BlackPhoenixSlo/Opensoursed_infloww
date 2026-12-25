import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { APPLY_WINDOW_MS } from "./eventBusReducer";
import {
  filterSseEvents,
  FOLLOWER_TIMEOUT_MS,
  HIDDEN_STEAL_DELAY_MS,
  matchesSseScope,
  PROBE_TIMEOUT_MS,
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

  it("filters events by scope and idle state, preserving relay any_scope alerts and badges stripping", () => {
    expect(matchesSseScope("model:a", "api2_chat_message", { __account_id: "a" })).toBe(true);
    expect(matchesSseScope("model:a", "api2_chat_message", { __account_id: "b" })).toBe(false);
    expect(matchesSseScope("model:a", "purchase_notified", { __account_id: "b" })).toBe(true);
    expect(matchesSseScope("model:a", "chat_bumped", { __account_id: "b" })).toBe(true);
    expect(matchesSseScope("model:a", "toasts", { __account_id: "b", toasts: [{ type: "tip" }] })).toBe(true);
    expect(matchesSseScope("model:a", "toasts", { __account_id: "b", toasts: [{ type: "subscribed", subType: "new_subscriber" }] })).toBe(true);
    expect(matchesSseScope("model:a", "toasts", { __account_id: "b", toasts: [{ type: "like" }] })).toBe(false);
    expect(matchesSseScope("badges", "purchase_notified", { __account_id: "b" })).toBe(true);
    expect(matchesSseScope("badges", "api2_chat_message", { __account_id: "b" })).toBe(false);
    expect(matchesSseScope("model:a", "resync", {})).toBe(true);
    expect(filterSseEvents([
      ["api2_chat_message", { __account_id: "a", api2_chat_message: { id: 1 } }],
      ["api2_chat_message", { __account_id: "b", api2_chat_message: { id: 2, isTip: true } }],
      ["purchase_notified", { __account_id: "a", purchase_notified: { notif_id: "p1" } }],
      ["purchase_notified", { __account_id: "b", purchase_notified: { notif_id: "p2" } }],
    ], "model:a", true)).toHaveLength(3);
    const badgeOut = filterSseEvents([
      ["chat_responded", { __account_id: "b", chat_responded: { fan_id: 7, message: { text: "secret" } } }],
    ], "badges", false);
    expect(badgeOut).toHaveLength(1);
    expect((badgeOut[0][1].chat_responded as Record<string, unknown>).message).toBeUndefined();
  });

  it.each(["model:a", "badges"] as const)("passes another Creator's queue frames on %s", (scope) => {
    const frames: Parameters<typeof filterSseEvents>[0] = [
      ["chat_queue_update", { __account_id: "b", chat_queue_update: { queue_id: "q1", sent: 1 } }],
      ["chat_queue_finish", { __account_id: "b", chat_queue_finish: { queue_id: "q1" } }],
      ["notif_counts_changed", { __account_id: "b", notif_counts_changed: {} }],
    ];
    expect(filterSseEvents(frames, scope, false).map((q) => q[0])).toEqual(frames.map((q) => q[0]));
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
  const flush = async () => {
    for (let r = 0; r < 4; r++) {
      for (let i = 0; i < 6; i++) await Promise.resolve();
      await new Promise((res) => setImmediate(res));
    }
    for (let i = 0; i < 6; i++) await Promise.resolve();
  };
  const tick = async (ms = 80) => {
    await flush();
    vi.advanceTimersByTime(ms);
    await flush();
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
    vi.restoreAllMocks();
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
    const origPost = BroadcastChannel.prototype.postMessage;
    let leaderId = "";
    let forceHiddenLeader = false;
    let dropLeaderHb = false;
    const bcSpy = vi.spyOn(BroadcastChannel.prototype, "postMessage").mockImplementation(function (this: BroadcastChannel, msg: unknown) {
      const m = msg as { type?: string; from?: string; visible?: boolean } | null;
      if (m?.type === "claim" && m.from && !leaderId) leaderId = m.from;
      if (dropLeaderHb && m?.type === "hb") return;
      if (forceHiddenLeader && m?.type === "hb" && m.from === leaderId) {
        return origPost.call(this, { ...m, visible: false });
      }
      return origPost.call(this, msg);
    });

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

    forceHiddenLeader = true;
    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });

    await tick(PROBE_TIMEOUT_MS + 100);
    expect(locks.stealCalls).toHaveLength(0);

    await tick(HIDDEN_STEAL_DELAY_MS - PROBE_TIMEOUT_MS + 50);
    await tick(80);

    expect(locks.stealCalls.length).toBeGreaterThanOrEqual(1);
    expect(sock1.readyState).toBe(FakeEventSource.CLOSED);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("last_event_id=e1.30");

    forceHiddenLeader = false;
    live()[0].onopen?.();
    live()[0].emit("api2_chat_message", "e1.31", JSON.stringify({ __account_id: "A", n: "from-t2" }));
    await tick(APPLY_WINDOW_MS + 20);
    expect(got1).toEqual(["from-t2"]);
    expect(got2).toEqual(["from-t2"]);

    const t3 = await openTab("u1");
    t3.events.eventBus.setScope("all");
    await tick(100);
    const stealsBefore = locks.stealCalls.length;
    dropLeaderHb = true;
    await tick(FOLLOWER_TIMEOUT_MS + 100);
    await tick(80);
    expect(locks.stealCalls.length).toBeGreaterThan(stealsBefore);
    expect(live()).toHaveLength(1);
    bcSpy.mockRestore();
  });

  it("steals after PROBE_TIMEOUT_MS when a hidden leader stops answering heartbeat probes", async () => {
    const origPost = BroadcastChannel.prototype.postMessage;
    let frozenLeaderId = "";
    let freezeLeader = false;
    const probesSeen: string[] = [];
    const bcSpy = vi.spyOn(BroadcastChannel.prototype, "postMessage").mockImplementation(function (this: BroadcastChannel, msg: unknown) {
      const m = msg as { type?: string; from?: string; nonce?: string } | null;
      if (m?.type === "claim" && m.from && !frozenLeaderId) frozenLeaderId = m.from;
      if (m?.type === "probe" && typeof m.nonce === "string") probesSeen.push(m.nonce);
      if (freezeLeader && m?.from === frozenLeaderId) return;
      return origPost.call(this, msg);
    });

    const t1 = await openTab("u1");
    const t2 = await openTab("u1");

    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();
    sock1.emit("ping", "e1.60", JSON.stringify({ id: "e1.60", ts: Date.now() / 1000 }));
    await tick(20);

    t2.events.eventBus.setScope("all");
    await tick(100);
    expect(live()).toHaveLength(1);

    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
    await tick(20);

    freezeLeader = true;
    probesSeen.length = 0;
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));

    await tick(PROBE_TIMEOUT_MS - 100);
    expect(probesSeen.length).toBeGreaterThanOrEqual(1);
    expect(locks.stealCalls).toHaveLength(0);

    await tick(200);
    await tick(80);
    expect(locks.stealCalls).toHaveLength(1);
    expect(sock1.readyState).toBe(FakeEventSource.CLOSED);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("last_event_id=e1.60");
    bcSpy.mockRestore();
  });

  it("ignores stale pre-freeze hb without replyTo and steals on fresh visible tab open when leader is frozen", async () => {
    const origPost = BroadcastChannel.prototype.postMessage;
    let frozenLeaderId = "";
    let freezeLeader = false;
    vi.spyOn(BroadcastChannel.prototype, "postMessage").mockImplementation(function (this: BroadcastChannel, msg: unknown) {
      const m = msg as { type?: string; from?: string } | null;
      if (m?.type === "claim" && m.from && !frozenLeaderId) frozenLeaderId = m.from;
      if (freezeLeader && m?.from === frozenLeaderId) return;
      return origPost.call(this, msg);
    });

    const t1 = await openTab("u1");
    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();
    sock1.emit("ping", "e1.65", JSON.stringify({ id: "e1.65", ts: Date.now() / 1000 }));
    await tick(20);

    freezeLeader = true;
    const t2 = await openTab("u1");
    t2.events.eventBus.setScope("all");
    await flush();

    const ch = new BroadcastChannel("chatterly-sse-v2:u:u1:legacy");
    origPost.call(ch, { type: "hb", from: frozenLeaderId, visible: false, lastEventId: "e1.65" });
    await flush();
    ch.close();

    await tick(PROBE_TIMEOUT_MS + 50);
    await tick(80);
    expect(locks.stealCalls).toHaveLength(1);
    expect(sock1.readyState).toBe(FakeEventSource.CLOSED);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("last_event_id=e1.65");
  });

  it("broadcasts ping cursor alone so follower resumes from ping id without later frames", async () => {
    const t1 = await openTab("u1");
    const t2 = await openTab("u1");

    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();

    t2.events.eventBus.setScope("all");
    await tick(100);
    expect(live()).toHaveLength(1);

    sock1.emit("ping", "e1.77", JSON.stringify({ id: "e1.77", ts: Date.now() / 1000 }));
    await tick(20);

    t1.events.eventBus.unwatch();
    await tick(120);

    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("last_event_id=e1.77");
  });

  it("never broadcasts a cursor covering still-buffered frames across ping, error, or sudden leader pagehide", async () => {
    const t1PageHide: (() => void)[] = [];
    const origAddWin = window.addEventListener.bind(window);
    const winSpy = vi.spyOn(window, "addEventListener").mockImplementation((type, fn, opts) => {
      if (type === "pagehide" && typeof fn === "function") t1PageHide.push(fn as () => void);
      return origAddWin(type, fn, opts);
    });

    const t1 = await openTab("u1");
    t1.events.eventBus.setScope("all");
    await tick(80);
    winSpy.mockRestore();
    expect(t1PageHide.length).toBeGreaterThanOrEqual(1);

    const sock1 = live()[0];
    sock1.onopen?.();

    const t2 = await openTab("u1");
    t2.events.eventBus.setScope("all");
    await tick(100);
    expect(live()).toHaveLength(1);

    t1.events.eventBus.on("api2_chat_message", () => {});
    t2.events.eventBus.on("api2_chat_message", () => {});
    sock1.emit("api2_chat_message", "e1.81", JSON.stringify({ __account_id: "A", n: 1 }));
    sock1.emit("api2_chat_message", "e1.82", JSON.stringify({ __account_id: "A", n: 2 }));
    await new Promise((r) => setImmediate(r));

    const seenCursors: string[] = [];
    const origPost = BroadcastChannel.prototype.postMessage;
    const bcSpy = vi.spyOn(BroadcastChannel.prototype, "postMessage").mockImplementation(function (this: BroadcastChannel, msg: unknown) {
      const id = (msg as { lastEventId?: string } | null)?.lastEventId;
      if (id) seenCursors.push(id);
      return origPost.call(this, msg);
    });

    sock1.emit("api2_chat_message", "e1.83", JSON.stringify({ __account_id: "A", n: 3 }));
    sock1.emit("ping", "e1.84", JSON.stringify({ id: "e1.84", ts: Date.now() / 1000 }));
    sock1.onerror?.();
    await new Promise((r) => setImmediate(r));

    expect(seenCursors).not.toContain("e1.83");
    expect(seenCursors).not.toContain("e1.84");
    bcSpy.mockRestore();

    for (const fn of t1PageHide) fn();
    await tick(120);

    expect(sock1.readyState).toBe(FakeEventSource.CLOSED);
    expect(live()).toHaveLength(1);
    const followerSock = live()[0]!;
    expect(followerSock).not.toBe(sock1);
    expect(followerSock.url).toContain("last_event_id=e1.82");
    expect(followerSock.url).not.toContain("e1.83");
    expect(followerSock.url).not.toContain("e1.84");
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

  it("discards buffered hot-window frames on resetIdentity instead of flushing them into cleared caches", async () => {
    const t1 = await openTab("u1");
    const seen: unknown[] = [];
    t1.events.eventBus.on("api2_chat_message", (e) => seen.push(e.n));
    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();

    sock1.emit("api2_chat_message", "e1.1", JSON.stringify({ __account_id: "A", n: 1 }));
    sock1.emit("api2_chat_message", "e1.2", JSON.stringify({ __account_id: "A", n: 2 }));
    expect(seen).toEqual([1, 2]);
    sock1.emit("api2_chat_message", "e1.3", JSON.stringify({ __account_id: "A", n: 3 }));
    expect(seen).toEqual([1, 2]);

    t1.reset.runIdentityResets();
    expect(seen).toEqual([1, 2]);
    expect(sock1.readyState).toBe(FakeEventSource.CLOSED);
  });

  it("preserves pre-idle cursor across idle pings when waking in shared mode", async () => {
    const t1 = await openTab("u1");
    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();
    sock1.emit("ping", "e1.10", JSON.stringify({ id: "e1.10", ts: Date.now() / 1000 }));
    await tick(20);

    t1.events.eventBus.idle(true);
    await tick(20);
    const idleSock = live()[0];
    idleSock.onopen?.();
    expect(idleSock.url).toContain("scope=money");
    idleSock.emit("ping", "e1.25", JSON.stringify({ id: "e1.25", ts: Date.now() / 1000 }));
    await tick(20);

    t1.events.eventBus.idle(false);
    await tick(20);
    const wokeSock = live()[0];
    expect(wokeSock.url).toContain("scope=all");
    expect(wokeSock.url).toContain("last_event_id=e1.10");
    expect(wokeSock.url).not.toContain("last_event_id=e1.25");
  });

  it("restores direct unshared streams on persisted bfcache pageshow", async () => {
    delete (navigator as { locks?: unknown }).locks;
    const t1 = await openTab("u1");
    t1.events.eventBus.setScope("model:A");
    await tick(80);
    expect(live()).toHaveLength(1);
    const firstSock = live()[0];

    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    await tick(120);
    expect(firstSock.readyState).toBe(FakeEventSource.CLOSED);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("scope=model%3AA");
  });

  it("rejects delayed frames from a superseded leader and resyncs stale followers on cursorless takeover", async () => {
    const origPost = BroadcastChannel.prototype.postMessage;
    let firstLeaderId = "";
    let firstLeaderTerm = 0;
    let freezeFirst = false;
    vi.spyOn(BroadcastChannel.prototype, "postMessage").mockImplementation(function (this: BroadcastChannel, msg: unknown) {
      const m = msg as { type?: string; from?: string; term?: number } | null;
      if (m?.type === "claim" && m.from && !firstLeaderId) {
        firstLeaderId = m.from;
        firstLeaderTerm = m.term ?? 0;
      }
      if (freezeFirst && m?.from === firstLeaderId) return;
      return origPost.call(this, msg);
    });

    const t1 = await openTab("u1");
    const t2 = await openTab("u1");
    const got2: unknown[] = [];
    let resync2 = 0;
    t2.events.eventBus.on("api2_chat_message", (e) => got2.push(e.tag));
    t2.events.eventBus.on("resync", () => { resync2 += 1; });

    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();
    sock1.emit("ping", "e1.50", JSON.stringify({ id: "e1.50", ts: Date.now() / 1000 }));
    await tick(20);

    t2.events.eventBus.setScope("all");
    await tick(100);

    freezeFirst = true;
    const t3 = await openTab("u1");
    t3.events.eventBus.setScope("all");
    await tick(PROBE_TIMEOUT_MS + 100);
    await tick(80);
    const sock3 = live()[0];
    sock3.onopen?.();
    await tick(20);
    expect(resync2).toBeGreaterThanOrEqual(1);

    const ch = new BroadcastChannel("chatterly-sse-v2:u:u1:legacy");
    origPost.call(ch, {
      type: "events",
      from: firstLeaderId,
      term: firstLeaderTerm,
      events: [["api2_chat_message", { __account_id: "A", tag: "stale-old-leader" }]],
      lastEventId: "e1.40",
    });
    await tick(20);
    ch.close();
    expect(got2).not.toContain("stale-old-leader");
  });

  it("drops SSE sharing immediately when a share token appears in storage", async () => {
    const t1 = await openTab("u1");
    t1.events.eventBus.setScope("all");
    await tick(80);
    expect(live()).toHaveLength(1);

    window.localStorage.setItem("chatterly:share_token", "tok123");
    window.dispatchEvent(new StorageEvent("storage", { key: "chatterly:share_token", newValue: "tok123" }));
    await tick(120);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("t=tok123");
    window.localStorage.removeItem("chatterly:share_token");
    window.dispatchEvent(new StorageEvent("storage", { key: "chatterly:share_token", newValue: null }));
  });

  it("falls back to direct EventSource when navigator.locks throws synchronously or rejects", async () => {
    Object.defineProperty(navigator, "locks", {
      value: { request: () => { throw new DOMException("blocked", "SecurityError"); } },
      configurable: true,
    });
    const tSync = await openTab("u1");
    tSync.events.eventBus.setScope("model:A");
    await tick(120);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("scope=model%3AA");
    tSync.events.eventBus.unwatch();

    Object.defineProperty(navigator, "locks", {
      value: { request: () => Promise.reject(new DOMException("blocked", "SecurityError")) },
      configurable: true,
    });
    const t1 = await openTab("u1");
    t1.events.eventBus.setScope("model:A");
    await tick(120);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("scope=model%3AA");
  });

  it("resyncs a returning follower whose hello cursor lags behind the leader", async () => {
    const t1 = await openTab("u1");
    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();
    sock1.emit("ping", "e1.90", JSON.stringify({ id: "e1.90", ts: Date.now() / 1000 }));
    await tick(20);

    const t2 = await openTab("u1");
    let resync2 = 0;
    t2.events.eventBus.on("resync", () => { resync2 += 1; });
    const ch = new BroadcastChannel("chatterly-sse-v2:u:u1:legacy");
    t2.events.eventBus.setScope("all");
    await tick(80);
    expect(resync2).toBe(0);

    const spyPost = vi.spyOn(BroadcastChannel.prototype, "postMessage");
    ch.postMessage({ type: "hello", id: "fake-returning", scope: "all", idle: false, types: [], lastEventId: "e1.50" });
    await tick(20);
    const resyncReplies = spyPost.mock.calls
      .map(([m]) => m as { type?: string; resync?: boolean; to?: string })
      .filter((m) => m?.type === "state" && m.resync && m.to === "fake-returning");
    expect(resyncReplies.length).toBeGreaterThanOrEqual(1);
    spyPost.mockRestore();
    ch.close();
  });

  it("carries safe delivered cursor across shared -> unconfirmed -> shared transitions for the same principal", async () => {
    const t1 = await openTab("u1");
    t1.events.eventBus.on("api2_chat_message", () => {});
    t1.events.eventBus.setScope("all");
    await tick(80);
    const sock1 = live()[0];
    sock1.onopen?.();
    sock1.emit("api2_chat_message", "e1.11", JSON.stringify({ __account_id: "A", n: 1 }));
    sock1.emit("api2_chat_message", "e1.12", JSON.stringify({ __account_id: "A", n: 2 }));
    sock1.emit("api2_chat_message", "e1.13", JSON.stringify({ __account_id: "A", n: 3 }));

    t1.identity.suspendSseIdentity();
    await tick(80);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("last_event_id=e1.12");
    expect(live()[0].url).not.toContain("e1.13");

    t1.identity.setPerfIdentity("user", "u1", null, true);
    await tick(80);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("last_event_id=e1.12");
  });

  it("opens zero transient EventSources when pop-outs boot with unconfirmed snapshot identity, delivers leader events, and fails over on leader close", async () => {
    const mainPageHide: Array<() => void> = [];
    const origAdd = window.addEventListener.bind(window);
    const addSpy = vi.spyOn(window, "addEventListener").mockImplementation((type: string, fn: EventListenerOrEventListenerObject, opts?: boolean | AddEventListenerOptions) => {
      if (type === "pagehide" && typeof fn === "function") mainPageHide.push(fn as () => void);
      return origAdd(type, fn, opts);
    });

    const bootPopout = async (scope: "all" | `model:${string}`) => {
      vi.resetModules();
      const identity = await import("./perfIdentity");
      const reset = await import("./identityReset");
      const events = await import("./events");
      const ctx = { events, identity, reset };
      opened.push(ctx);
      identity.setPerfIdentity("user", "u1", null, false);
      events.eventBus.setScope(scope);
      await tick(80);
      identity.setPerfIdentity("user", "u1", null, true);
      await tick(80);
      return ctx;
    };

    const main = await bootPopout("all");
    addSpy.mockRestore();
    expect(FakeEventSource.all).toHaveLength(1);
    expect(live()).toHaveLength(1);
    const mainSock = live()[0];
    mainSock.onopen?.();
    await tick(20);

    const p1 = await bootPopout("model:A");
    const p2 = await bootPopout("model:B");
    const p3 = await bootPopout("model:C");
    expect(FakeEventSource.all).toHaveLength(1);
    expect(live()).toHaveLength(1);

    const gotP1: unknown[] = [];
    p1.events.eventBus.on("api2_chat_message", (e) => gotP1.push(e.n));
    main.events.eventBus.on("api2_chat_message", () => {});
    mainSock.emit("api2_chat_message", "e1.20", JSON.stringify({ __account_id: "A", n: 42 }));
    await tick(APPLY_WINDOW_MS + 20);
    expect(gotP1).toEqual([42]);

    for (const fn of mainPageHide) fn();
    await tick(120);
    expect(mainSock.readyState).toBe(FakeEventSource.CLOSED);
    expect(live()).toHaveLength(1);
    const failoverSock = live()[0];
    expect(failoverSock).not.toBe(mainSock);
    failoverSock.onopen?.();
    failoverSock.emit("api2_chat_message", "e1.21", JSON.stringify({ __account_id: "A", n: 43 }));
    await tick(APPLY_WINDOW_MS + 20);
    expect(gotP1).toEqual([42, 43]);
    expect(p2.events.eventBus.isConnected()).toBe(true);
    expect(p3.events.eventBus.isConnected()).toBe(true);
  });

  it("opens its own EventSource after the unconfirmed deferral cap when confirmation never arrives", async () => {
    vi.resetModules();
    const identity = await import("./perfIdentity");
    const reset = await import("./identityReset");
    const events = await import("./events");
    opened.push({ events, identity, reset });

    identity.setPerfIdentity("chatter", "c1", null, false);
    events.eventBus.setScope("all");
    await tick(500);
    expect(FakeEventSource.all).toHaveLength(0);

    await tick(1_200);
    expect(FakeEventSource.all).toHaveLength(1);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("scope=all");
  });

  it("still opens its EventSource if the unconfirmed deferral timer fires 2 ms early vs Date.now", async () => {
    vi.resetModules();
    const identity = await import("./perfIdentity");
    const reset = await import("./identityReset");
    const events = await import("./events");
    opened.push({ events, identity, reset });

    let deferCb: (() => void) | null = null;
    const origSetTimeout = globalThis.setTimeout;
    const setSpy = vi.spyOn(globalThis, "setTimeout").mockImplementation(((fn: TimerHandler, ms?: number, ...rest: unknown[]) => {
      if (ms === 1_500 && typeof fn === "function") {
        deferCb = fn as () => void;
        return 0 as unknown as ReturnType<typeof setTimeout>;
      }
      return origSetTimeout(fn, ms, ...rest);
    }) as typeof setTimeout);

    identity.setPerfIdentity("chatter", "c1", null, false);
    events.eventBus.setScope("all");
    setSpy.mockRestore();
    expect(deferCb).not.toBeNull();

    await tick(1_498);
    expect(FakeEventSource.all).toHaveLength(0);
    deferCb!();
    await tick(100);

    expect(FakeEventSource.all).toHaveLength(1);
    expect(live()).toHaveLength(1);
    expect(live()[0].url).toContain("scope=all");
  });

  it("Cell mode: post-unwatch deferred setScope reconnects on identity confirmation and mid-session suspend does not stall", async () => {
    vi.resetModules();
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    const cellFlag = await import("./cellFlag");
    cellFlag.resetCellFlagForTests();
    const relayMod = await import("./relay");
    const identity = await import("./perfIdentity");
    const reset = await import("./identityReset");
    const events = await import("./events");
    opened.push({ events, identity, reset });
    const getSpy = vi.spyOn(relayMod.relay, "get").mockResolvedValue({
      actor: "chatter:c1", grant_gen: 1, placement_gen: 1, cells: ["s02"], control: "s01",
      accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }],
    });

    try {
      identity.setPerfIdentity("chatter", "c1", null, true);
      events.eventBus.setScope("all");
      await tick(60);
      const initialCount = FakeEventSource.all.length;
      expect(initialCount).toBeGreaterThan(0);

      events.eventBus.unwatch();
      identity.suspendSseIdentity();
      events.eventBus.setScope("all");
      await tick(60);
      expect(FakeEventSource.all).toHaveLength(initialCount);

      identity.setPerfIdentity("chatter", "c1", null, true);
      await tick(60);
      expect(FakeEventSource.all.length).toBeGreaterThan(initialCount);
      expect(live().length).toBeGreaterThan(0);

      identity.suspendSseIdentity();
      events.eventBus.setScope("model:10");
      await tick(60);
      expect(live().length).toBeGreaterThan(0);
    } finally {
      getSpy.mockRestore();
      meta.remove();
      cellFlag.resetCellFlagForTests();
    }
  });

  it("Cell mode: a second tab keeps the one account a resync names and widens an unnamed one", async () => {
    vi.resetModules();
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    const map = {
      actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02"], control: "s01",
      accounts: [{ platform: "privacy", account_id: "10", cell: "s02" }, { platform: "privacy", account_id: "11", cell: "s02" }],
    };
    const spies: { mockRestore(): void }[] = [];
    const openCellTab = async () => {
      vi.resetModules();
      (await import("./cellFlag")).resetCellFlagForTests();
      spies.push(vi.spyOn((await import("./relay")).relay, "get").mockResolvedValue(map));
      const identity = await import("./perfIdentity");
      const reset = await import("./identityReset");
      const events = await import("./events");
      opened.push({ events, identity, reset });
      identity.setPerfIdentity("user", "u1", null);
      events.eventBus.setScope("all");
      await tick(80);
      return events.eventBus;
    };
    try {
      await openCellTab();
      const second = await openCellTab();
      const got: unknown[] = [];
      second.on("resync", (e) => got.push(e.accounts));
      const cell = live().filter((s) => s.url.includes("s02"));
      expect(cell).toHaveLength(1);
      cell[0].onopen?.();
      await tick(80);
      got.length = 0;
      cell[0].emit("resync", "e1.2", JSON.stringify({ resync: {}, accounts: ["10"], __account_id: "10", cell: "s02", data_gen: 1 }));
      await tick(80);
      cell[0].emit("resync", "e1.3", JSON.stringify({ resync: {}, cell: "s02", data_gen: 1 }));
      await tick(80);
      expect(got).toEqual([["10"], ["10", "11"]]);
    } finally {
      for (const s of spies) s.mockRestore();
      meta.remove();
    }
  });
});
