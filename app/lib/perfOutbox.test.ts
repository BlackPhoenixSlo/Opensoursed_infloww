import { afterEach, describe, expect, it, vi } from "vitest";

import REGISTRY from "./perfKinds.json";
import type { PerfEvent, PerfPhase } from "./perfLog";
import {
  BACKOFF_MAX_MS, BACKOFF_MIN_MS, CHUNK_EVENTS, MAX_AGE_MS, MAX_BYTES,
  createPerfOutbox, eventBytes, idbStore, memoryStore, outboxInit, outboxReduce, trimToBytes,
  type OutboxAction, type OutboxState, type OutboxStore, type SendResult,
} from "./perfOutbox";
import { readDraft, stashDraft } from "./pendingDraft";

const T0 = 1_800_000_000_000;
const ev = (kind: string, phase: PerfPhase = "done", ts = T0, pad = 0): PerfEvent =>
  ({ kind, phase, ts, opId: `o-${kind}-${ts}${"x".repeat(pad)}`, meta: {} });
const many = (n: number, kind = "chat.list", ts = T0, pad = 0) => Array.from({ length: n }, (_, i) => ev(kind, "done", ts + i, pad));
const run = (actions: OutboxAction[], from: OutboxState = outboxInit("d1")) => actions.reduce(outboxReduce, from);
const setUser = (p = "user:1"): OutboxAction => ({ type: "principal", principal: p });
const OK2 = { status: 200, body: { ok: true, inserted: 1, v: 2 } };
const keysOf = (s: OutboxState) => Object.keys(s.chunks);

describe("outboxReduce seal", () => {
  it("packs pending into chunks of at most 200 events", () => {
    const s = run([setUser(), { type: "add", events: many(450) }, { type: "seal", now: T0 }]);
    expect(Object.values(s.chunks).map((c) => c.events.length)).toEqual([CHUNK_EVENTS, CHUNK_EVENTS, 50]);
    expect(keysOf(s)).toEqual(["user:1:d1:0", "user:1:d1:1", "user:1:d1:2"]);
    expect(s.pending).toEqual([]);
  });

  it("splits by bytes at 48 KB", () => {
    const s = run([setUser(), { type: "add", events: many(10, "chat.list", T0, 10_000) }, { type: "seal", now: T0 }]);
    expect(Object.values(s.chunks).map((c) => c.events.length)).toEqual([4, 4, 2]);
  });

  it("keeps pending while no principal is known", () => {
    const s = run([{ type: "add", events: many(3) }, { type: "seal", now: T0 }]);
    expect(s.pending).toHaveLength(3);
    expect(keysOf(s)).toEqual([]);
  });
});

describe("outboxReduce reply", () => {
  const sealed = () => run([setUser(), { type: "add", events: many(8) }, { type: "seal", now: T0 }]);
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
      setUser(), { type: "add", events: evs.slice(0, 3) }, { type: "seal", now: T0 }, { type: "add", events: evs.slice(3) },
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
  it("switching principals drops and counts pending and sealed chunks", () => {
    const s = run([
      setUser("user:1"),
      { type: "add", events: many(5) }, { type: "seal", now: T0 }, { type: "add", events: many(2) },
      setUser("user:2"),
    ]);
    expect(keysOf(s)).toEqual([]);
    expect(s.pending).toEqual([]);
    expect(s.drops.principal).toBe(7);
    expect(s.principal).toBe("user:2");
  });

  it("same principal is a no-op", () => {
    const s = run([
      setUser("user:1"),
      { type: "add", events: many(5) }, { type: "seal", now: T0 }, setUser("user:1"),
    ]);
    expect(keysOf(s)).toEqual(["user:1:d1:0"]);
    expect(s.drops.principal).toBe(0);
  });
});

describe("outboxReduce rows (same-principal adoption)", () => {
  const stored = (key: string, age = 100) => ({ key, value: { events: many(3), savedAt: T0 - age } });
  it.each<[string, string, boolean]>([
    ["same principal + other doc adopted immediately", "user:1:d0:0", true],
    ["other principal untouched", "user:2:d0:0", false],
    ["own document untouched", "user:1:d1:0", false],
  ])("%s", (_n, key, adopted) => {
    const s = run([setUser(), { type: "rows", rows: [stored(key)], now: T0 }]);
    expect(keysOf(s)).toEqual(adopted ? [key] : []);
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

  it("full outbox keeps under 2 MB and counts drops", () => {
    const big = many(2_600, "frame", T0, 800);
    const s = run([setUser(), { type: "add", events: [ev("chat.open"), ...big] }, { type: "seal", now: T0 }]);
    expect(s.bytes).toBeLessThanOrEqual(MAX_BYTES);
    expect(s.drops.full).toBeGreaterThan(0);
    expect(Object.values(s.chunks).some((c) => c.events.some((e) => e.kind === "chat.open"))).toBe(true);
  });

  it("drops events older than 24 h", () => {
    const s = run([setUser(), { type: "add", events: [ev("chat.list", "done", T0 - MAX_AGE_MS - 1), ev("chat.list")] }, { type: "expire", now: T0 }]);
    expect(s.pending).toHaveLength(1);
    expect(s.drops.expired).toBe(1);
  });

  it("captureOff empties this principal's outbox", () => {
    const s = run([setUser(), { type: "add", events: many(3) }, { type: "seal", now: T0 }, { type: "add", events: many(2) }, { type: "captureOff" }]);
    expect([keysOf(s), s.pending, s.toDelete]).toEqual([[], [], ["user:1:d1:0"]]);
  });
});

describe("privacy", () => {
  it("keeps only allowlisted event fields and registry meta", () => {
    const raw = {
      ...ev("chat.open"), tabId: "t1", text: "typed secret", fanId: 999,
      meta: { message: "Failed to fetch fan 999 typed secret", typed: "secret" },
    } as PerfEvent;
    const s = run([setUser(), { type: "add", events: [raw] }]);
    const kept = s.pending[0];
    expect(Object.keys(kept).sort()).toEqual(["kind", "meta", "opId", "phase", "tabId", "ts"]);
    expect(JSON.stringify(kept)).not.toMatch(/secret|999/);
  });
});

describe("413 and expiry edges", () => {
  it("413 on a single event drops it, counts it and moves on", () => {
    const s0 = run([setUser(), { type: "add", events: many(1) }, { type: "seal", now: T0 }]);
    const s = outboxReduce(s0, { type: "reply", key: "user:1:d1:0", status: 413, now: T0, rand: 0.5 });
    expect([keysOf(s), s.toDelete, s.drops.full, s.retryAt]).toEqual([[], ["user:1:d1:0"], 1, 0]);
  });

  it("chunk expires 24 h after it was first written even when its events look fresh", () => {
    const s = run([setUser(), { type: "add", events: many(2, "chat.list", T0 + MAX_AGE_MS - 5) }, { type: "seal", now: T0 },
      { type: "expire", now: T0 + MAX_AGE_MS }]);
    expect([keysOf(s), s.drops.expired]).toEqual([[], 2]);
  });

  it("stored row first written > 24 h ago is deleted, not adopted", () => {
    const value = { events: many(2), savedAt: T0 - 100, firstAt: T0 - MAX_AGE_MS };
    const s = run([setUser(), { type: "rows", rows: [{ key: "user:1:d0:0", value }], now: T0 }]);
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

describe("createPerfOutbox", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    localStorage.clear();
    sessionStorage.clear();
  });

  it("failed POST persists to IDB, then success sends the events once and clears IDB without Web Locks, timers, or web storage mirrors", async () => {
    const lockSpy = vi.fn();
    vi.stubGlobal("navigator", { ...navigator, locks: { request: lockSpy, query: async () => ({ held: [], pending: [] }) } });
    const lsSet = vi.spyOn(Storage.prototype, "setItem");

    const store = memoryStore();
    const c = clock();
    const { sent, send } = sender([{ status: 503 }]);
    const box = createPerfOutbox({ docId: "d1", store, send, now: () => c.now(), rand: () => 0.5 });
    await box.setPrincipal("user:1");
    box.add(many(3));
    await box.flush();
    expect(await keysIn(store)).toEqual(["user:1:d1:0"]);
    await box.flush();
    expect(sent).toHaveLength(1);
    c.t += BACKOFF_MIN_MS;
    await box.flush();
    expect(sent.map((s) => s.events.length)).toEqual([3, 3]);
    expect(await store.list()).toEqual([]);
    expect(lockSpy).not.toHaveBeenCalled();
    expect(lsSet).not.toHaveBeenCalled();
    box.dispose();
  });

  it("reload mid-outage: next document adopts and sends persisted chunks immediately with their original envelope, while a never-lose pendingDraft survives", async () => {
    const draftKey = "chatterly:nudge-draft:outage";
    stashDraft(draftKey, { draft: { msg: "survives reload" }, base: { msg: "" }, at: T0 });

    const store = memoryStore();
    const first = createPerfOutbox({
      docId: "d1", store, send: async () => ({ status: 0 }), now: () => T0, rand: () => 0.5,
      env: { appVersion: "aaaaaaaa", parentTabId: "p1" },
    });
    await first.setPrincipal("user:1");
    first.add(many(4));
    await first.flush();
    await first.pagehide();
    first.dispose();
    expect(await keysIn(store)).toEqual(["user:1:d1:0"]);

    const send = vi.fn(async (_p: string, _e: PerfEvent[], _env?: unknown): Promise<SendResult> => OK2);
    const second = createPerfOutbox({
      docId: "d2", store, send, now: () => T0 + 2_000, rand: () => 0.5,
      env: { appVersion: "bbbbbbbb", parentTabId: null },
    });
    await second.setPrincipal("user:1");
    await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    expect(send.mock.calls[0][1].map((e) => e.ts)).toEqual(many(4).map((e) => e.ts));
    expect(send.mock.calls[0][2]).toEqual({ appVersion: "aaaaaaaa", parentTabId: "p1" });
    expect(await store.list()).toEqual([]);
    expect(readDraft<{ msg: string }>(draftKey)?.draft).toEqual({ msg: "survives reload" });
    second.dispose();
  });

  it("crash mid-outage (no pagehide): failed sends persist backlog to IDB and a restarted document delivers all 199 events", async () => {
    const store = memoryStore();
    const c = clock();
    const first = createPerfOutbox({ docId: "d1", store, send: async () => ({ status: 0 }), now: () => c.now(), rand: () => 0.5 });
    await first.setPrincipal("user:1");
    first.add(many(100, "chat.list", T0));
    await first.flush();
    c.t += 2_000;
    first.add(many(99, "chat.list", T0 + 100));
    await first.flush();
    first.dispose();
    expect((await store.list()).flatMap((r) => r.value.events)).toHaveLength(199);

    const { sent, send } = sender([]);
    const second = createPerfOutbox({ docId: "d2", store, send, now: () => c.now() + 1_000, rand: () => 0.5 });
    await second.setPrincipal("user:1");
    await vi.waitFor(() => expect(sent.flatMap((s) => s.events)).toHaveLength(199));
    expect(await store.list()).toEqual([]);
    second.dispose();
  });

  it("tab closed during outage then a new tab opens: new tab adopts and delivers all 200 events immediately", async () => {
    const store = memoryStore();
    const closedTab = createPerfOutbox({
      docId: "d1", store, send: async () => ({ status: 0 }), now: () => T0, rand: () => 0.5,
      env: { appVersion: "aaaaaaaa", parentTabId: "p1" },
    });
    await closedTab.setPrincipal("user:1");
    closedTab.add(many(200).map((e) => ({ ...e, tabId: "tab-closed" })));
    await closedTab.flush();
    await closedTab.pagehide();
    closedTab.dispose();
    expect(await keysIn(store)).toEqual(["user:1:d1:0"]);

    const send = vi.fn(async (_p: string, _e: PerfEvent[], _env?: unknown): Promise<SendResult> => OK2);
    const newTab = createPerfOutbox({
      docId: "d2", store, send, now: () => T0 + 1_000, rand: () => 0.5,
      env: { appVersion: "bbbbbbbb", parentTabId: null },
    });
    await newTab.setPrincipal("user:1");
    await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    expect(send.mock.calls[0][1]).toHaveLength(200);
    expect(send.mock.calls[0][2]).toEqual({ appVersion: "aaaaaaaa", parentTabId: "p1" });
    expect(await store.list()).toEqual([]);
    newTab.dispose();
  });

  it("unload mid-outage drops events older than 24 h and writes the rest synchronously to IDB", async () => {
    const store = memoryStore();
    const box = createPerfOutbox({ docId: "d1", store, send: async () => ({ status: 0 }), now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1");
    box.add([ev("chat.list", "done", T0 - MAX_AGE_MS), ev("chat.open", "start")]);
    await box.pagehide();
    expect((await store.list()).flatMap((r) => r.value.events.map((e) => `${e.kind}:${e.phase}`))).toEqual(["chat.open:start"]);
    box.dispose();
  });

  it("lost ack: the same events go again (server dedupes)", async () => {
    const c = clock();
    const { sent, send } = sender([{ status: 0 }]);
    const box = createPerfOutbox({ docId: "d1", store: memoryStore(), send, now: () => c.now(), rand: () => 0.5 });
    await box.setPrincipal("user:1");
    box.add(many(2));
    await box.flush();
    c.t += BACKOFF_MAX_MS;
    await box.flush();
    expect(sent).toHaveLength(2);
    expect(sent[1].events).toEqual(sent[0].events);
    box.dispose();
  });

  it("second principal never sends the first's; expired rows are pruned after 24 h", async () => {
    const store = memoryStore();
    await store.apply([
      { key: "user:1:d0:0", value: { events: many(2), savedAt: T0 - 1_000 } },
      { key: "user:1:d0:1", value: { events: many(2), savedAt: T0 - MAX_AGE_MS - 1 } },
    ], []);
    const { sent, send } = sender([]);
    const box = createPerfOutbox({ docId: "d1", store, send, now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:2");
    box.add(many(1, "chat.open"));
    await box.flush();
    expect(sent.map((s) => [s.principal, s.events.length])).toEqual([["user:2", 1]]);
    expect(await keysIn(store)).toEqual(["user:1:d0:0"]);
    box.dispose();
  });

  it("events added while switching principals belong to the new one, not sealed under the old", async () => {
    const store = memoryStore();
    const { sent, send } = sender([]);
    const box = createPerfOutbox({ docId: "d1", store, send, now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1");
    box.add(many(2, "chat.open"));
    const switching = box.setPrincipal("user:2");
    box.add(many(3, "chat.list"));
    await switching;
    await box.flush();
    expect(sent.map((s) => [s.principal, s.events.map((e) => e.kind)])).toEqual([["user:2", ["chat.list", "chat.list", "chat.list"]]]);
    expect(box.state().drops.principal).toBe(2);
    box.dispose();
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
    await box.setPrincipal("user:1");
    box.add(many(2));
    await box.flush();
    c.t += BACKOFF_MIN_MS;
    await box.flush();
    expect(sent).toHaveLength(2);
    expect(box.state().chunks).toEqual({});
    box.dispose();
  });

  it("captureOff deletes this principal's chunks without leaving a capture-off marker or localStorage mirror", async () => {
    const store = memoryStore();
    await store.apply([
      { key: "user:1:d0:0", value: { events: many(2), savedAt: T0 } },
      { key: "user:2:d0:0", value: { events: many(2), savedAt: T0 } },
    ], []);
    const box = createPerfOutbox({ docId: "d1", store, send: async () => ({ status: 0 }), now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1");
    box.add(many(2));
    await box.pagehide();
    await box.captureOff();
    expect(await keysIn(store)).toEqual(["user:2:d0:0"]);
    expect(box.state().pending).toEqual([]);
    expect(localStorage.getItem("perf-outbox-off:user:1")).toBeNull();
    box.dispose();
  });

  it("413 split on a persisted chunk replaces the parent atomically", async () => {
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
    await box.setPrincipal("user:1");
    box.add(many(8));
    await box.pagehide();
    await box.flush();
    const left = (await base.list()).flatMap((r) => r.value.events.map((e) => e.ts)).sort((x, y) => x - y);
    expect(left).toEqual(many(8).map((e) => e.ts));
    box.dispose();
  });

  it("healthy outbox does 0 IDB writes and 0 reads during normal flushes; failed flush persists once and pagehide does not rewrite", async () => {
    const base = memoryStore();
    const applySpy = vi.fn(base.apply);
    const getSpy = vi.fn(base.get);
    const listSpy = vi.fn(base.list);
    const store: OutboxStore = { list: listSpy, get: getSpy, apply: applySpy };
    const { send } = sender([OK2, { status: 503 }]);
    const box = createPerfOutbox({ docId: "d1", store, send, now: () => T0, rand: () => 0.5 });
    await box.setPrincipal("user:1");
    listSpy.mockClear();
    box.add(many(2));
    await box.flush();
    expect(applySpy).toHaveBeenCalledTimes(0);
    expect(getSpy).toHaveBeenCalledTimes(0);
    expect(listSpy).toHaveBeenCalledTimes(0);

    box.add(many(2));
    await box.flush();
    expect(await keysIn(base)).toEqual(["user:1:d1:1"]);
    expect(applySpy).toHaveBeenCalledTimes(1);
    await box.pagehide();
    expect(applySpy).toHaveBeenCalledTimes(1);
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
