import { afterEach, describe, expect, it, vi } from "vitest";

import REGISTRY from "./perfKinds.json";
import type { PerfEvent, PerfPhase } from "./perfLog";
import {
  ADOPT_AFTER_MS, BACKOFF_MAX_MS, BACKOFF_MIN_MS, CHUNK_EVENTS, HEARTBEAT_MS, MAX_BYTES, MAX_AGE_MS, SAVE_EVERY_MS,
  createPerfOutbox, eventBytes, idbStore, memoryStore, outboxInit, outboxReduce, trimToBytes,
  type OutboxAction, type OutboxLocks, type OutboxState, type OutboxStore, type SendResult,
} from "./perfOutbox";

const T0 = 1_800_000_000_000;
const ev = (kind: string, phase: PerfPhase = "done", ts = T0, pad = 0): PerfEvent =>
  ({ kind, phase, ts, opId: `o-${kind}-${ts}${"x".repeat(pad)}`, meta: {} });
const many = (n: number, kind = "chat.list", ts = T0, pad = 0) => Array.from({ length: n }, (_, i) => ev(kind, "done", ts + i, pad));
const run = (actions: OutboxAction[], from: OutboxState = outboxInit("d1")) => actions.reduce(outboxReduce, from);
const confirmed = (p = "user:1"): OutboxAction => ({ type: "principal", principal: p, confirmed: true });
const OK2 = { status: 200, body: { ok: true, inserted: 1, v: 2 } };
const keysOf = (s: OutboxState) => Object.keys(s.chunks);

describe("outboxReduce seal", () => {
  it("packs pending into chunks of at most 200 events", () => {
    const s = run([confirmed(), { type: "add", events: many(450) }, { type: "seal", now: T0 }]);
    expect(Object.values(s.chunks).map((c) => c.events.length)).toEqual([CHUNK_EVENTS, CHUNK_EVENTS, 50]);
    expect(keysOf(s)).toEqual(["user:1:d1:0", "user:1:d1:1", "user:1:d1:2"]);
    expect(s.pending).toEqual([]);
  });

  it("splits by bytes at 48 KB", () => {
    const s = run([confirmed(), { type: "add", events: many(10, "chat.list", T0, 10_000) }, { type: "seal", now: T0 }]);
    expect(Object.values(s.chunks).map((c) => c.events.length)).toEqual([4, 4, 2]);
  });

  it("keeps pending while no principal is known", () => {
    const s = run([{ type: "add", events: many(3) }, { type: "seal", now: T0 }]);
    expect(s.pending).toHaveLength(3);
    expect(keysOf(s)).toEqual([]);
  });
});

describe("outboxReduce reply", () => {
  const sealed = () => run([confirmed(), { type: "add", events: many(8) }, { type: "seal", now: T0 }]);
  it.each<[string, number, unknown, boolean]>([
    ["v2 ok deletes", 200, { ok: true, inserted: 8, v: 2 }, false],
    ["legacy ok keeps", 200, { ok: true, inserted: 8 }, true],
    ["ok:false keeps", 200, { ok: false, v: 2 }, true],
    ["401 keeps", 401, undefined, true],
    ["429 keeps", 429, undefined, true],
    ["500 keeps", 500, undefined, true],
    ["503 keeps", 503, undefined, true],
    ["network keeps", 0, undefined, true],
  ])("%s", (_name, status, body, kept) => {
    const s = outboxReduce(sealed(), { type: "reply", key: "user:1:d1:0", status, body, now: T0, rand: 0.5 });
    expect(keysOf(s)).toEqual(kept ? ["user:1:d1:0"] : []);
    expect(s.toDelete).toEqual(kept ? [] : ["user:1:d1:0"]);
    expect(s.retryAt).toBe(kept ? T0 + BACKOFF_MIN_MS : 0);
  });

  it("413 halves the chunk and retries at once", () => {
    const s = outboxReduce(sealed(), { type: "reply", key: "user:1:d1:0", status: 413, now: T0, rand: 0.5 });
    expect(Object.values(s.chunks).map((c) => c.events.length)).toEqual([4, 4]);
    expect(s.limit).toBe(4);
    expect(s.toDelete).toEqual(["user:1:d1:0"]);
    expect(s.retryAt).toBe(0);
  });

  it("backoff 10 s doubling to 5 min, ±20 % jitter; retryNow resets the wait", () => {
    let s = sealed();
    const waits: number[] = [];
    for (let i = 0; i < 7; i++) {
      s = outboxReduce(s, { type: "reply", key: "user:1:d1:0", status: 503, now: T0, rand: 0.5 });
      waits.push(s.retryAt - T0);
    }
    expect(waits).toEqual([10_000, 20_000, 40_000, 80_000, 160_000, BACKOFF_MAX_MS, BACKOFF_MAX_MS]);
    const lo = outboxReduce(sealed(), { type: "reply", key: "user:1:d1:0", status: 0, now: T0, rand: 0 });
    const hi = outboxReduce(sealed(), { type: "reply", key: "user:1:d1:0", status: 0, now: T0, rand: 1 });
    expect([lo.retryAt - T0, hi.retryAt - T0]).toEqual([8_000, 12_000]);
    expect(outboxReduce(s, { type: "retryNow", now: T0 + 1 }).retryAt).toBe(T0 + 1);
  });
});

describe("outboxReduce ack", () => {
  it("removes events by docId:seq from pending and chunks without counting them lost", () => {
    const doc = "00000000-0000-4000-8000-000000000000";
    const evs = many(5).map((e, i) => ({ ...e, meta: { docId: doc, seq: i } }));
    const s = run([
      confirmed(), { type: "add", events: evs.slice(0, 3) }, { type: "seal", now: T0 }, { type: "add", events: evs.slice(3) },
      { type: "ack", ids: [`${doc}:0`, `${doc}:4`] },
    ]);
    expect(Object.values(s.chunks).map((c) => c.events.map((e) => e.meta?.seq))).toEqual([[1, 2]]);
    expect(s.pending.map((e) => e.meta?.seq)).toEqual([3]);
    expect(s.drops).toEqual({ full: 0, expired: 0, principal: 0 });
    const gone = outboxReduce(s, { type: "ack", ids: [`${doc}:1`, `${doc}:2`] });
    expect(gone.chunks).toEqual({});
    expect(gone.toDelete).toEqual(["user:1:d1:0"]);
  });
});

describe("outboxReduce principal", () => {
  it("provisional replaced by a different answer deletes and counts its chunks", () => {
    const s = run([
      { type: "principal", principal: "user:1", confirmed: false },
      { type: "add", events: many(5) }, { type: "seal", now: T0 }, { type: "add", events: many(2) },
      confirmed("user:2"),
    ]);
    expect(keysOf(s)).toEqual([]);
    expect(s.pending).toEqual([]);
    expect(s.toDelete).toEqual(["user:1:d1:0"]);
    expect(s.drops.principal).toBe(7);
    expect([s.principal, s.provisional]).toEqual(["user:2", false]);
  });

  it("same answer just confirms", () => {
    const s = run([
      { type: "principal", principal: "user:1", confirmed: false },
      { type: "add", events: many(5) }, { type: "seal", now: T0 }, confirmed("user:1"),
    ]);
    expect(keysOf(s)).toEqual(["user:1:d1:0"]);
    expect([s.provisional, s.drops.principal]).toEqual([false, 0]);
  });
});

describe("outboxReduce rows (adoption)", () => {
  const stored = (key: string, age: number) => ({ key, value: { events: many(3), savedAt: T0 - age } });
  it.each<[string, string, number, boolean]>([
    ["same principal older than 60 s", "user:1:d0:0", ADOPT_AFTER_MS + 1, true],
    ["same principal fresh (live tab)", "user:1:d0:0", ADOPT_AFTER_MS - 1, false],
    ["other principal", "user:2:d0:0", ADOPT_AFTER_MS + 1, false],
    ["own document", "user:1:d1:0", ADOPT_AFTER_MS + 1, false],
  ])("%s", (_n, key, age, adopted) => {
    const s = run([confirmed(), { type: "rows", rows: [stored(key, age)], now: T0 }]);
    expect(keysOf(s)).toEqual(adopted ? [key] : []);
  });

  it("adopts nothing while the principal is provisional", () => {
    const s = run([
      { type: "principal", principal: "user:1", confirmed: false },
      { type: "rows", rows: [stored("user:1:d0:0", ADOPT_AFTER_MS + 1)], now: T0 },
    ]);
    expect(keysOf(s)).toEqual([]);
  });
});

describe("bounds", () => {
  it("drops frame/scroll/input, then old capture.stats, then network, then oldest, protected last", () => {
    const events = [
      ev("tab.vis", "done", T0 + 1), ev("chat.open", "done", T0 + 2), ev("chat.list", "requested", T0 + 3),
      ev("frame", "done", T0 + 4), ev("net.queue", "done", T0 + 5), ev("capture.stats", "done", T0 + 6),
      ev("scroll", "done", T0 + 7), ev("chat.messages", "waiting", T0 + 8), ev("capture.stats", "done", T0 + 9),
      ev("input", "done", T0 + 10), ev("update.recovery", "start", T0 + 11), ev("chat.send", "start", T0 + 12),
    ];
    const order: string[] = [];
    let left = events;
    while (left.length) {
      const total = left.reduce((n, e) => n + new TextEncoder().encode(JSON.stringify(e)).length, 0);
      const kept = trimToBytes(left, total - 1);
      expect(kept).toHaveLength(left.length - 1);
      order.push(...left.filter((e) => !kept.includes(e)).map((e) => `${e.kind}/${e.phase}`));
      left = kept;
    }
    expect(order).toEqual([
      "frame/done", "scroll/done", "input/done", "capture.stats/done", "net.queue/done", "chat.list/requested", "capture.stats/done", "chat.send/start",
      "tab.vis/done", "chat.open/done", "chat.messages/waiting", "update.recovery/start",
    ]);
  });

  it("every registry bulk kind outside net.* drops before normal kinds", () => {
    const bulk = Object.entries(REGISTRY.class).filter(([k, c]) => c === "bulk" && k !== "net" && !k.startsWith("net.")).map(([k]) => k);
    expect(bulk.length).toBeGreaterThan(0);
    for (const kind of bulk) {
      const events = [ev("chat.list", "requested", T0 + 2), ev(kind, "done", T0 + 1)];
      const total = events.reduce((n, e) => n + eventBytes(e), 0);
      expect(trimToBytes(events, total - 1).map((e) => e.kind)).toEqual(["chat.list"]);
    }
  });

  it("a normal net.* kind keeps the normal tier", () => {
    const events = [ev("chat.list", "requested", T0 + 2), ev("net.probe", "done", T0 + 1)];
    const total = events.reduce((n, e) => n + eventBytes(e), 0);
    expect(trimToBytes(events, total - 1).map((e) => `${e.kind}/${e.phase}`)).toEqual(["net.probe/done"]);
  });

  it("full outbox keeps under 2 MB per principal and counts drops", () => {
    const big = many(2_600, "frame", T0, 800);
    const s = run([confirmed(), { type: "add", events: [ev("chat.open"), ...big] }, { type: "seal", now: T0 }]);
    expect(s.bytes).toBeLessThanOrEqual(MAX_BYTES);
    expect(s.drops.full).toBeGreaterThan(0);
    expect(Object.values(s.chunks).some((c) => c.events.some((e) => e.kind === "chat.open"))).toBe(true);
  });

  it("drops events older than 24 h", () => {
    const s = run([confirmed(), { type: "add", events: [ev("chat.list", "done", T0 - MAX_AGE_MS - 1), ev("chat.list")] }, { type: "expire", now: T0 }]);
    expect(s.pending).toHaveLength(1);
    expect(s.drops.expired).toBe(1);
  });

  it("captureOff empties this principal's outbox", () => {
    const s = run([confirmed(), { type: "add", events: many(3) }, { type: "seal", now: T0 }, { type: "add", events: many(2) }, { type: "captureOff" }]);
    expect([keysOf(s), s.pending, s.toDelete]).toEqual([[], [], ["user:1:d1:0"]]);
  });
});

describe("privacy", () => {
  it("keeps only allowlisted event fields and registry meta", () => {
    const raw = {
      ...ev("chat.open"), tabId: "t1", text: "typed secret", fanId: 999,
      meta: { message: "Failed to fetch fan 999 typed secret", typed: "secret" },
    } as PerfEvent;
    const s = run([confirmed(), { type: "add", events: [raw] }]);
    const kept = s.pending[0];
    expect(Object.keys(kept).sort()).toEqual(["kind", "meta", "opId", "phase", "tabId", "ts"]);
    expect(JSON.stringify(kept)).not.toMatch(/secret|999/);
  });
});

describe("413 and expiry edges", () => {
  it("413 on a single event drops it, counts it and moves on", () => {
    const s0 = run([confirmed(), { type: "add", events: many(1) }, { type: "seal", now: T0 }]);
    const s = outboxReduce(s0, { type: "reply", key: "user:1:d1:0", status: 413, now: T0, rand: 0.5 });
    expect([keysOf(s), s.toDelete, s.drops.full, s.retryAt]).toEqual([[], ["user:1:d1:0"], 1, 0]);
  });

  it("chunk expires 24 h after it was first written even when its events look fresh", () => {
    const s = run([confirmed(), { type: "add", events: many(2, "chat.list", T0 + MAX_AGE_MS - 5) }, { type: "seal", now: T0 },
      { type: "expire", now: T0 + MAX_AGE_MS }]);
    expect([keysOf(s), s.drops.expired]).toEqual([[], 2]);
  });

  it("stored row with a fresh heartbeat but first written > 24 h ago is deleted, not adopted", () => {
    const value = { events: many(2), savedAt: T0 - ADOPT_AFTER_MS - 1, firstAt: T0 - MAX_AGE_MS };
    const s = run([confirmed(), { type: "rows", rows: [{ key: "user:1:d0:0", value }], now: T0 }]);
    expect([keysOf(s), s.toDelete]).toEqual([[], ["user:1:d0:0"]]);
  });
});

type Sent = { principal: string; events: PerfEvent[] };
const sender = (replies: SendResult[]) => {
  const sent: Sent[] = [];
  const send = vi.fn(async (principal: string, events: PerfEvent[]) => {
    sent.push({ principal, events });
    return replies.shift() ?? OK2;
  });
  return { sent, send };
};
const clock = (t = T0) => ({ t, now() { return this.t; } });

const keysIn = async (store: OutboxStore) => (await store.list()).map((r) => r.key);
const sessionOf = (m: Map<string, string>) => ({ getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) });
const fakeLocks = ({ gate, held = new Set<string>() }: { gate?: Promise<void>; held?: Set<string> }) => ({
  request: async (name: string, a: unknown, b?: unknown) => {
    const cb = (typeof a === "function" ? a : b) as (lock: Lock | null) => unknown;
    const ifAvailable = typeof a === "object" && a !== null && (a as LockOptions).ifAvailable;
    if (name.startsWith("perf-outbox:")) {
      if (gate) await gate;
      if (ifAvailable && held.has(name)) return cb(null);
    }
    return cb({ name, mode: "exclusive" } as Lock);
  },
}) as unknown as OutboxLocks;

describe("createPerfOutbox", () => {
  afterEach(() => vi.useRealTimers());

  it("failed POST then success sends the events once", async () => {
    const store = memoryStore();
    const c = clock();
    const { sent, send } = sender([{ status: 503 }]);
    const box = createPerfOutbox({ docId: "d1", store, send, now: () => c.now(), rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add(many(3));
    await box.flush();
    expect(await keysIn(store)).toEqual(["user:1:d1:0"]);
    await box.flush();
    expect(sent).toHaveLength(1);
    c.t += BACKOFF_MIN_MS;
    await box.flush();
    expect(sent.map((s) => s.events.length)).toEqual([3, 3]);
    expect(await store.list()).toEqual([]);
    box.dispose();
  });

  it("reload mid-outage: a new document adopts and sends the saved chunks on its own once they are 60 s old", async () => {
    vi.useFakeTimers({ now: T0 });
    const store = memoryStore();
    const first = createPerfOutbox({ docId: "d1", store, send: async () => ({ status: 0 }), session: null, rand: () => 0.5 });
    await first.setPrincipal("user:1", true);
    first.add(many(4));
    await first.flush();
    await first.pagehide();
    first.dispose();

    const { sent, send } = sender([]);
    const second = createPerfOutbox({ docId: "d2", store, send, session: null, rand: () => 0.5 });
    await second.setPrincipal("user:1", true);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(sent).toEqual([]);
    await vi.advanceTimersByTimeAsync(ADOPT_AFTER_MS);
    expect(sent.map((s) => s.events.map((e) => e.ts))).toEqual([many(4).map((e) => e.ts)]);
    expect(await store.list()).toEqual([]);
    second.dispose();
  });

  const dying = () => {
    const l = { alive: true, locks: {} as OutboxLocks };
    l.locks = {
      request: (name: string, a: unknown, b?: unknown) => {
        const cb = (typeof a === "function" ? a : b) as (lock: Lock | null) => unknown;
        return l.alive ? Promise.resolve(cb({ name, mode: "exclusive" } as Lock)) : new Promise(() => {});
      },
    } as unknown as OutboxLocks;
    return l;
  };
  const sharedOf = (m: Map<string, string>) => ({ ...sessionOf(m), removeItem: (k: string) => void m.delete(k) });
  const ticks = async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); };
  const otherTabsSee = (key: string) =>
    window.dispatchEvent(new StorageEvent("storage", { key, newValue: window.localStorage.getItem(key) }));
  const storedEvents = async (store: OutboxStore) =>
    (await store.list()).flatMap((r) => r.value.events.map((e) => `${e.kind}:${e.phase}`));

  it("unload mid-outage: events still in memory reach the store before any lock grant or store read answers", async () => {
    const l = dying();
    const store = memoryStore();
    const box = createPerfOutbox({ docId: "d1", store, send: async () => ({ status: 0 }), locks: l.locks, session: null, shared: sharedOf(new Map()), now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add([ev("chat.open", "start"), ev("chat.open", "error", T0 + 1)]);
    l.alive = false;
    void box.pagehide();
    await ticks();
    expect(await storedEvents(store)).toEqual(["chat.open:start", "chat.open:error"]);
    box.dispose();
  });

  it("unload mid-outage writes nothing once another tab turned capture off", async () => {
    const l = dying();
    const store = memoryStore();
    const mk = (docId: string) => createPerfOutbox({ docId, store, send: async () => ({ status: 0 }), locks: l.locks, session: null, shared: window.localStorage, now: () => T0, rand: () => 0.5 });
    const [a, b] = [mk("d1"), mk("d2")];
    await a.setPrincipal("user:1", true);
    await b.setPrincipal("user:1", true);
    b.add([ev("chat.open", "start")]);
    await a.captureOff();
    otherTabsSee("perf-outbox-off:user:1");
    l.alive = false;
    void b.pagehide();
    await ticks();
    expect(await keysIn(store)).toEqual(["user:1:capture-off"]);
    a.dispose();
    b.dispose();
    window.localStorage.clear();
  });

  it("unload mid-outage drops events older than 24 h", async () => {
    const l = dying();
    const store = memoryStore();
    const box = createPerfOutbox({ docId: "d1", store, send: async () => ({ status: 0 }), locks: l.locks, session: null, shared: sharedOf(new Map()), now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add([ev("chat.list", "done", T0 - MAX_AGE_MS), ev("chat.open", "start")]);
    l.alive = false;
    void box.pagehide();
    await ticks();
    expect(await storedEvents(store)).toEqual(["chat.open:start"]);
    box.dispose();
  });

  it("lost ack: the same events go again (server dedupes)", async () => {
    const c = clock();
    const { sent, send } = sender([{ status: 0 }]);
    const box = createPerfOutbox({ docId: "d1", store: memoryStore(), send, now: () => c.now(), rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add(many(2));
    await box.flush();
    c.t += BACKOFF_MAX_MS;
    await box.flush();
    expect(sent).toHaveLength(2);
    expect(sent[1].events).toEqual(sent[0].events);
    box.dispose();
  });

  it("second principal never sends the first's; it expires after 24 h", async () => {
    const store = memoryStore();
    await store.apply([
      { key: "user:1:d0:0", value: { events: many(2), savedAt: T0 - ADOPT_AFTER_MS * 2 } },
      { key: "user:1:d0:1", value: { events: many(2), savedAt: T0 - MAX_AGE_MS - 1 } },
    ], []);
    const { sent, send } = sender([]);
    const box = createPerfOutbox({ docId: "d1", store, send, now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:2", true);
    box.add(many(1, "chat.open"));
    await box.flush();
    expect(sent.map((s) => [s.principal, s.events.length])).toEqual([["user:2", 1]]);
    expect(await keysIn(store)).toEqual(["user:1:d0:0"]);
    box.dispose();
  });

  it("events added while switching principals belong to the new one, not sealed under the old", async () => {
    const store = memoryStore();
    const { sent, send } = sender([]);
    const box = createPerfOutbox({ docId: "d1", store, send, now: () => T0, rand: () => 0.5, session: null });
    await box.setPrincipal("user:1", true);
    box.add(many(2, "chat.open"));
    const switching = box.setPrincipal("user:2", true);
    box.add(many(3, "chat.list"));
    await switching;
    await box.flush();
    expect(sent.map((s) => [s.principal, s.events.map((e) => e.kind)])).toEqual([["user:2", ["chat.list", "chat.list", "chat.list"]]]);
    expect(box.state().drops.principal).toBe(0);
    expect((await store.list()).map((r) => [r.key, r.value.events.map((e) => e.kind)])).toEqual([["user:1:d1:0", ["chat.open", "chat.open"]]]);
    box.dispose();
  });

  it("an adopted chunk is replayed with the envelope of the page that saved it", async () => {
    vi.useFakeTimers({ now: T0 });
    const store = memoryStore();
    const first = createPerfOutbox({
      docId: "d1", store, send: async () => ({ status: 0 }), session: null, rand: () => 0.5, env: { appVersion: "aaaaaaaa", parentTabId: "p1" },
    });
    await first.setPrincipal("user:1", true);
    first.add(many(2));
    await first.persist();
    first.dispose();
    const send = vi.fn(async (_p: string, _e: PerfEvent[], _env?: unknown): Promise<SendResult> => OK2);
    const second = createPerfOutbox({ docId: "d2", store, send, session: null, rand: () => 0.5, env: { appVersion: "bbbbbbbb", parentTabId: null } });
    await second.setPrincipal("user:1", true);
    second.add(many(1, "chat.open"));
    await second.flush();
    await vi.advanceTimersByTimeAsync(ADOPT_AFTER_MS * 2);
    expect(send.mock.calls.map((c) => [c[1].length, c[2]])).toEqual([
      [1, { appVersion: "bbbbbbbb", parentTabId: null }],
      [2, { appVersion: "aaaaaaaa", parentTabId: "p1" }],
    ]);
    second.dispose();
  });

  it("confirm deletes what was saved under a different provisional principal", async () => {
    const store = memoryStore();
    const session = new Map<string, string>([["perf-outbox-principal", "user:1"]]);
    const box = createPerfOutbox({ docId: "d1", store, send: async () => OK2, now: () => T0, rand: () => 0.5, session: sessionOf(session) });
    box.add(many(3));
    await box.persist();
    expect(await keysIn(store)).toEqual(["user:1:d1:0"]);
    await box.setPrincipal("user:2", true);
    expect(await store.list()).toEqual([]);
    expect(box.state().drops.principal).toBe(3);
    expect(session.get("perf-outbox-principal")).toBe("user:2");
    box.dispose();
  });

  it("provisional rows of a closed page are dropped and counted when a reload confirms someone else", async () => {
    vi.useFakeTimers({ now: T0 });
    const store = memoryStore();
    const session = new Map<string, string>([["perf-outbox-principal", "user:1"]]);
    const p1 = createPerfOutbox({ docId: "d1", store, send: async () => OK2, session: sessionOf(session), rand: () => 0.5 });
    p1.add(many(3));
    await p1.persist();
    p1.dispose();
    expect(await keysIn(store)).toEqual(["user:1:d1:0"]);

    const p2 = createPerfOutbox({ docId: "d2", store, send: async () => OK2, session: sessionOf(session), rand: () => 0.5 });
    await p2.setPrincipal("user:2", true);
    await vi.advanceTimersByTimeAsync(ADOPT_AFTER_MS + 1_000);
    expect(await store.list()).toEqual([]);
    expect(p2.state().drops.principal).toBe(3);
    p2.dispose();

    const { sent, send } = sender([]);
    const p3 = createPerfOutbox({ docId: "d3", store, send, session: null, rand: () => 0.5 });
    await p3.setPrincipal("user:1", true);
    await vi.advanceTimersByTimeAsync(ADOPT_AFTER_MS * 2);
    expect(sent).toEqual([]);
    p3.dispose();
  });

  it("IndexedDB throwing → memory only, still sends", async () => {
    const broken: OutboxStore = {
      list: () => Promise.reject(new Error("x")),
      get: () => Promise.reject(new Error("x")),
      apply: () => { throw new Error("x"); },
    };
    const c = clock();
    const { sent, send } = sender([{ status: 500 }]);
    const box = createPerfOutbox({ docId: "d1", store: broken, send, now: () => c.now(), rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add(many(2));
    await box.flush();
    c.t += BACKOFF_MIN_MS;
    await box.flush();
    expect(sent).toHaveLength(2);
    expect(box.state().chunks).toEqual({});
    box.dispose();
  });

  it("lock held by another tab → skip that chunk but keep it", async () => {
    const locks = fakeLocks({ held: new Set(["perf-outbox:user:1:d1:0"]) });
    const { sent, send } = sender([]);
    const box = createPerfOutbox({ docId: "d1", store: memoryStore(), send, locks, now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add(many(250));
    await box.persist();
    await box.flush();
    expect(sent.map((s) => s.events.length)).toEqual([50]);
    expect(Object.keys(box.state().chunks)).toEqual(["user:1:d1:0"]);
    box.dispose();
  });

  it("resumed tab does not resend a chunk another tab adopted, acked and deleted", async () => {
    const store = memoryStore();
    const c = clock();
    const a = sender([{ status: 0 }]);
    const tabA = createPerfOutbox({ docId: "d1", store, send: a.send, now: () => c.now(), rand: () => 0.5 });
    await tabA.setPrincipal("user:1", true);
    tabA.add(many(3));
    await tabA.flush();
    c.t += ADOPT_AFTER_MS + 1;
    const b = sender([]);
    const tabB = createPerfOutbox({ docId: "d2", store, send: b.send, now: () => c.now(), rand: () => 0.5 });
    await tabB.setPrincipal("user:1", true);
    await tabB.flush();
    expect(b.sent).toHaveLength(1);
    expect(await store.list()).toEqual([]);
    await tabA.flush();
    expect(a.sent).toHaveLength(1);
    expect(tabA.state().chunks).toEqual({});
    tabA.dispose();
    tabB.dispose();
  });

  it("a row orphaned after this tab booted is adopted when the tab comes back into view", async () => {
    const store = memoryStore();
    const c = clock();
    const b = sender([]);
    const tabB = createPerfOutbox({ docId: "d2", store, send: b.send, now: () => c.now(), rand: () => 0.5 });
    await tabB.setPrincipal("user:1", true);
    const a = sender([{ status: 0 }]);
    const tabA = createPerfOutbox({ docId: "d1", store, send: a.send, now: () => c.now(), rand: () => 0.5 });
    await tabA.setPrincipal("user:1", true);
    tabA.add(many(3));
    await tabA.flush();
    tabA.dispose();
    c.t += ADOPT_AFTER_MS + 1;
    await tabB.visible();
    await vi.waitFor(() => expect(b.sent).toHaveLength(1));
    tabB.dispose();
  });

  it("send waiting on a lock does not go out after the principal changed", async () => {
    let release!: () => void;
    const locks = fakeLocks({ gate: new Promise<void>((r) => { release = r; }) });
    const { sent, send } = sender([]);
    const box = createPerfOutbox({ docId: "d1", store: memoryStore(), send, locks, now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add(many(2));
    await box.persist();
    const flushed = box.flush();
    await box.setPrincipal("user:2", true);
    release();
    await flushed;
    expect(sent).toEqual([]);
    box.dispose();
  });

  it("capture:false in one tab stops every tab writing or sending that principal", async () => {
    const store = memoryStore();
    const c = clock();
    const mk = (docId: string, s = sender([])) =>
      ({ s, box: createPerfOutbox({ docId, store, send: s.send, now: () => c.now(), rand: () => 0.5 }) });
    const [a, b, d, e] = [mk("d1"), mk("d2"), mk("d3"), mk("d4")];
    for (const t of [a, b, d, e]) await t.box.setPrincipal("user:1", true);
    b.box.add(many(2));
    await b.box.persist();
    d.box.add(many(2));
    e.box.add(many(2));
    expect(await keysIn(store)).toEqual(["user:1:d2:0"]);
    await a.box.captureOff();
    window.dispatchEvent(new StorageEvent("storage", { key: "perf-outbox-off:user:1", newValue: window.localStorage.getItem("perf-outbox-off:user:1") }));
    c.t += HEARTBEAT_MS;
    await b.box.persist();
    await d.box.persist();
    expect(await keysIn(store)).toEqual(["user:1:capture-off"]);
    await e.box.flush();
    await b.box.flush();
    b.box.add(many(1));
    await b.box.persist();
    expect([b.s.sent, d.s.sent, e.s.sent]).toEqual([[], [], []]);
    expect(await keysIn(store)).toEqual(["user:1:capture-off"]);
    for (const t of [a, b, d, e]) t.box.dispose();
    window.localStorage.clear();
  });

  it("capture:false deletes this principal's chunks, other documents included", async () => {
    const store = memoryStore();
    await store.apply([
      { key: "user:1:d0:0", value: { events: many(2), savedAt: T0 } },
      { key: "user:2:d0:0", value: { events: many(2), savedAt: T0 } },
    ], []);
    const box = createPerfOutbox({ docId: "d1", store, send: async () => ({ status: 0 }), now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add(many(2));
    await box.persist();
    await box.captureOff();
    expect(await keysIn(store)).toEqual(["user:2:d0:0", "user:1:capture-off"]);
    expect(box.state().pending).toEqual([]);
    box.dispose();
  });

  it("2 MB bound holds across two pages of one principal", async () => {
    const store = memoryStore();
    const mk = (docId: string) => createPerfOutbox({ docId, store, send: async () => ({ status: 0 }), now: () => T0 + 10_000, rand: () => 0.5 });
    const a = mk("d1");
    const b = mk("d2");
    await a.setPrincipal("user:1", true);
    await b.setPrincipal("user:1", true);
    a.add(many(1_200, "chat.list", T0, 1_000));
    await a.persist();
    b.add(many(1_200, "chat.list", T0 + 5_000, 1_000));
    await b.persist();
    const rows = await store.list();
    expect(rows.reduce((n, r) => n + r.value.events.reduce((m, e) => m + eventBytes(e), 0), 0)).toBeLessThanOrEqual(MAX_BYTES);
    expect(b.state().drops.full).toBeGreaterThan(0);
    a.dispose();
    b.dispose();
  });

  it("413 split replaces the parent atomically: a close after one write keeps every event", async () => {
    const base = memoryStore();
    let armed = false;
    let closed = false;
    const store: OutboxStore = {
      list: () => base.list(),
      get: (k) => base.get(k),
      apply: async (puts, dels) => {
        if (closed) throw new Error("closed");
        await base.apply(puts, dels);
        if (armed) closed = true;
      },
    };
    const send = vi.fn(async (): Promise<SendResult> => {
      if (armed) return OK2;
      armed = true;
      return { status: 413 };
    });
    const box = createPerfOutbox({ docId: "d1", store, send, now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add(many(8));
    await box.persist();
    await box.flush();
    const left = (await base.list()).flatMap((r) => r.value.events.map((e) => e.ts)).sort((x, y) => x - y);
    expect(left).toEqual(many(8).map((e) => e.ts));
    box.dispose();
  });

  it("healthy outbox writes 0 IDB rows and takes 0 locks; outage writes every 5 s", async () => {
    vi.useFakeTimers({ now: T0 });
    const base = memoryStore();
    const applySpy = vi.fn(base.apply);
    const getSpy = vi.fn(base.get);
    const listSpy = vi.fn(base.list);
    const store: OutboxStore = { list: listSpy, get: getSpy, apply: applySpy };
    const lockSpy = vi.fn(async (_n: string, a: unknown, b?: unknown) => {
      const cb = (typeof a === "function" ? a : b) as (lock: Lock | null) => unknown;
      return cb({ name: _n, mode: "exclusive" } as Lock);
    });
    const locks = { request: lockSpy } as unknown as OutboxLocks;
    const { send } = sender([OK2, { status: 503 }]);
    const box = createPerfOutbox({ docId: "d1", store, locks, send, rand: () => 0.5 });
    await box.setPrincipal("user:1", true);
    box.add(many(2));
    await vi.advanceTimersByTimeAsync(SAVE_EVERY_MS * 2);
    expect(await base.list()).toEqual([]);
    expect(applySpy).toHaveBeenCalledTimes(0);
    await box.flush();
    expect(applySpy).toHaveBeenCalledTimes(0);
    expect(getSpy).toHaveBeenCalledTimes(0);
    expect(lockSpy).toHaveBeenCalledTimes(0);

    box.add(many(2));
    await box.flush();
    expect(await keysIn(base)).toEqual(["user:1:d1:1"]);
    box.add(many(2));
    await vi.advanceTimersByTimeAsync(SAVE_EVERY_MS);
    expect(await keysIn(base)).toEqual(["user:1:d1:1", "user:1:d1:2"]);
    box.dispose();
  });
});

describe("idbStore", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("commits readwrite transactions at once so unload writes survive a reload, readonly ones not", async () => {
    const commits: IDBTransactionMode[] = [];
    const req = <T>(result: T) => ({ result }) as IDBRequest<T>;
    const store = { getAllKeys: () => req([]), getAll: () => req([]), get: () => req(undefined), put: vi.fn(), delete: vi.fn() };
    const db = {
      transaction: (_: string, mode: IDBTransactionMode) => {
        const t = {
          objectStore: () => store,
          commit: () => { commits.push(mode); },
          oncomplete: null as null | (() => void),
        };
        queueMicrotask(() => t.oncomplete?.());
        return t;
      },
    };
    vi.stubGlobal("indexedDB", {
      open: () => {
        const r = { result: db, onsuccess: null as null | (() => void) };
        queueMicrotask(() => r.onsuccess?.());
        return r;
      },
    });
    const s = idbStore()!;
    await s.list();
    await s.get("k");
    expect(commits).toEqual([]);
    await s.apply([{ key: "k", value: { events: [] } as never }], ["old"]);
    expect(commits).toEqual(["readwrite"]);
    expect(store.put).toHaveBeenCalledWith({ events: [] }, "k");
  });
});
