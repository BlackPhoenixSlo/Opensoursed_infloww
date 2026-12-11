import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { classifyAnswer, KEEP_ENDED_MS, MAX_AGE_MS, PENDING_WAIT_MS, type Outcome } from "@/lib/outbox";
import { RelayError } from "@/lib/relay";
import type { StoredRow } from "@/lib/outboxStore";

const shared = vi.hoisted(() => ({ relay: null as unknown }));
vi.mock("@/lib/relay", async (orig) => (shared.relay ??= await orig()) as object);

type Flusher = typeof import("./outboxFlusher");
type Handler = (() => void) | null;

const rows = new Map<string, StoredRow>();
const log: string[] = [];
let afterGetAll: (() => void) | null = null;
let stalledPuts: Array<() => void> | null = null;
let failPut: ((v: StoredRow) => boolean) | null = null;
let failDelete: ((k: string) => boolean) | null = null;

function stubIndexedDB() {
  const db = {
    onclose: null as Handler,
    createObjectStore: () => {},
    transaction() {
      const request = (run: () => unknown, stall = false) => {
        const req = { result: undefined as unknown, error: null };
        const go = () => { req.result = run(); tx.oncomplete?.(); };
        if (stall && stalledPuts) stalledPuts.push(go); else queueMicrotask(go);
        return req;
      };
      const tx = {
        oncomplete: null as Handler, onerror: null as Handler, onabort: null as Handler, error: null,
        objectStore: () => ({
          put: (v: StoredRow) => failPut?.(v)
            ? (queueMicrotask(() => tx.onabort?.()), { result: undefined, error: new DOMException("quota", "QuotaExceededError") })
            : request(() => { log.push(`put:${v.opId}:${v.status}`); rows.set(v.opId, structuredClone(v)); }, true),
          get: (k: string) => request(() => structuredClone(rows.get(k))),
          getAll: () => request(() => {
            const out = [...rows.values()].map((r) => structuredClone(r));
            const hook = afterGetAll;
            afterGetAll = null;
            hook?.();
            return out;
          }),
          delete: (k: string) => failDelete?.(k)
            ? (queueMicrotask(() => tx.onabort?.()), { result: undefined, error: new DOMException("quota", "QuotaExceededError") })
            : request(() => { log.push(`delete:${k}`); rows.delete(k); }),
        }),
      };
      return tx;
    },
  };
  vi.stubGlobal("indexedDB", {
    open() {
      const req = { result: db, error: null, onupgradeneeded: null as Handler, onsuccess: null as Handler, onerror: null as Handler };
      queueMicrotask(() => { req.onupgradeneeded?.(); req.onsuccess?.(); });
      return req;
    },
  });
}

class FakeLocks {
  held = new Set<string>();
  queues = new Map<string, Array<() => void>>();
  async request<T>(name: string, a: unknown, b?: (lock: unknown) => Promise<T>): Promise<T> {
    const opts = (typeof a === "function" ? {} : a) as { ifAvailable?: boolean; signal?: AbortSignal };
    const cb = (typeof a === "function" ? a : b) as (lock: unknown) => Promise<T>;
    if (opts.signal?.aborted) throw new DOMException("aborted", "AbortError");
    if (this.held.has(name)) {
      if (opts.ifAvailable) return cb(null);
      await new Promise<void>((r, j) => {
        this.queues.set(name, [...(this.queues.get(name) ?? []), r]);
        opts.signal?.addEventListener("abort", () => {
          this.queues.set(name, (this.queues.get(name) ?? []).filter((q) => q !== r));
          j(new DOMException("aborted", "AbortError"));
        });
      });
    }
    this.held.add(name);
    try {
      return await cb({ name });
    } finally {
      const next = this.queues.get(name)?.shift();
      if (next) next(); else this.held.delete(name);
    }
  }
}

class FakeChannel {
  static all: FakeChannel[] = [];
  onmessage: ((e: { data: unknown }) => void) | null = null;
  constructor() { FakeChannel.all.push(this); }
  postMessage(data: unknown) {
    for (const c of FakeChannel.all) if (c !== this) queueMicrotask(() => c.onmessage?.({ data: structuredClone(data) }));
  }
}

const BODY = JSON.stringify({ text: "hey", locked_text: false, price: 0, media_files: [7], reply_to_message_id: 5 });
const SEND = { opId: "op1", accountId: "acct", fanId: "9", employeeId: 3, agency: "u1", body: BODY };
const PRINCIPAL = "u1:3";

function stored(opId: string, extra: Partial<StoredRow> = {}): StoredRow {
  return {
    opId, fan: "acct:9", principal: PRINCIPAL, createdAt: Date.now(), status: "queued", cell: "c1",
    request: { ...SEND }, ...extra,
  };
}

interface Tab {
  f: Flusher;
  replays: StoredRow[];
  cells: string[];
  readiness: Map<string, { ready: boolean; ledger: boolean | null }>;
  cellOf: (account: string) => string | null;
  answers: Array<() => unknown>;
  who: { login: string; agencyOf: (account: string) => string | null } | null;
}

async function tab(): Promise<Tab> {
  vi.resetModules();
  const f = await import("./outboxFlusher");
  const t: Tab = {
    f, replays: [], cells: [], readiness: new Map([["c1", { ready: true, ledger: true }]]),
    cellOf: () => "c1", answers: [], who: { login: "u1", agencyOf: () => "u1" },
  };
  f.setOutboxDeps({
    cellNow: (a) => t.cellOf(a),
    cellOf: async (a) => { const c = t.cellOf(a); t.cells.push(String(c)); return c; },
    readiness: async (c) => t.readiness.get(c) ?? { ready: false, ledger: null },
    identity: async () => t.who,
    replay: async (row) => {
      t.replays.push(row);
      log.push(`post:${row.opId}`);
      const next = t.answers.shift();
      return next ? next() : { id: 100, text: "hey" };
    },
  });
  f.setOutboxPrincipal(PRINCIPAL);
  return t;
}

const settle = () => vi.advanceTimersByTimeAsync(0);

async function via<T>(f: Flusher, send: import("./outboxFlusher").OutboxSend, post: () => Promise<T>, onQueued: () => void, at = Date.now()): Promise<T> {
  const hold = await f.holdOutbox(send, { uploading: false, at });
  return hold ? hold.send(send.body, post, onQueued, at) : post();
}

beforeEach(() => {
  vi.useFakeTimers();
  rows.clear();
  log.length = 0;
  afterGetAll = null;
  stalledPuts = null;
  failPut = null;
  failDelete = null;
  localStorage.clear();
  FakeChannel.all = [];
  stubIndexedDB();
  vi.stubGlobal("navigator", { ...navigator, locks: new FakeLocks() });
  vi.stubGlobal("BroadcastChannel", FakeChannel);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("hold + send: save before sending", () => {
  it("writes the row to IndexedDB before the POST leaves, drops it on 200", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    const post = vi.fn(async () => { log.push("post:direct"); return { id: 1 }; });
    await expect(via(a.f, SEND, post, vi.fn())).resolves.toEqual({ id: 1 });
    expect(log).toEqual(["put:op1:queued", "put:op1:flushing", "post:direct", "delete:op1"]);
    expect(rows.size).toBe(0);
  });

  it("stores the exact request bytes and the principal", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    let seen: StoredRow | undefined;
    await via(a.f, SEND, async () => { seen = rows.get("op1"); return { id: 1 }; }, vi.fn());
    const { opId, ...request } = SEND;
    expect(seen?.opId).toBe(opId);
    expect(seen?.request).toEqual(request);
    expect(seen?.request.body).toBe(BODY);
    expect(seen?.principal).toBe(PRINCIPAL);
  });

  it.each<[string, (t: Tab) => void]>([
    ["ledger unknown (probe unanswered, never seen on)", (t) => { t.readiness.delete("c1"); }],
    ["ledger off", (t) => { t.readiness.set("c1", { ready: true, ledger: false }); }],
    ["Creator not on the Cell map", (t) => { t.cellOf = () => null; }],
  ])("%s → saved row dropped, direct send", async (_, arrange) => {
    const a = await tab();
    arrange(a);
    if (!_.startsWith("ledger unknown")) await a.f.warmOutbox("acct");
    const post = vi.fn(async () => ({ id: 1 }));
    await via(a.f, SEND, post, vi.fn());
    expect(post).toHaveBeenCalledTimes(1);
    expect(log).toEqual(["put:op1:queued", "delete:op1"]);
  });

  it("a tab opened while its Cell is down still saves before POSTing once ledger:on was seen", async () => {
    const before = await tab();
    await before.f.warmOutbox("acct");
    const a = await tab();
    a.readiness.delete("c1");
    const post = vi.fn(async () => { log.push("post:direct"); throw new TypeError("Failed to fetch"); });
    const queued = vi.fn();
    void via(a.f, SEND, post, queued);
    await settle();
    expect(log.slice(0, 3)).toEqual(["put:op1:queued", "put:op1:flushing", "post:direct"]);
    expect(queued).toHaveBeenCalledTimes(1);
    expect(rows.get("op1")?.status).toBe("queued");
  });

  it("first send in a cold tab probes the Cell before choosing direct vs saved", async () => {
    const a = await tab();
    const post = vi.fn(async () => { log.push("post:direct"); return { id: 1 }; });
    await via(a.f, SEND, post, vi.fn());
    expect(log).toEqual(["put:op1:queued", "put:op1:flushing", "post:direct", "delete:op1"]);
  });

  it("the readiness probe outlasts Caddy's GET retry (2500 ms try + 1 s dial)", async () => {
    const a = await tab();
    const waits: Array<number | undefined> = [];
    a.f.setOutboxDeps({ readiness: async (_c, ms) => { waits.push(ms); return { ready: true, ledger: true }; } });
    await via(a.f, SEND, async () => ({ id: 1 }), vi.fn());
    expect(waits).toHaveLength(1);
    expect(waits[0]).toBeGreaterThan(3_500);
  });

  it("cold Cell map → refreshed once before giving up on the outbox", async () => {
    const a = await tab();
    a.f.setOutboxDeps({ cellNow: () => null });
    const post = vi.fn(async () => { log.push("post:direct"); return { id: 1 }; });
    await via(a.f, SEND, post, vi.fn());
    expect(a.cells).toEqual(["c1"]);
    expect(log).toEqual(["put:op1:queued", "put:op1:flushing", "post:direct", "delete:op1"]);
  });

  it("two tabs sending to one fan at once → one POST, the other waits behind it", async () => {
    const a = await tab();
    const b = await tab();
    await a.f.warmOutbox("acct");
    await b.f.warmOutbox("acct");
    let finishA!: (v: unknown) => void;
    const postA = vi.fn(() => new Promise((r) => { finishA = r; }));
    const postB = vi.fn(async () => ({ id: 2 }));
    const queuedB = vi.fn();
    const doneA = via(a.f, SEND, postA, vi.fn());
    const doneB = via(b.f, { ...SEND, opId: "op2" }, postB, queuedB);
    await settle();
    expect(postA).toHaveBeenCalledTimes(1);
    expect(postB).not.toHaveBeenCalled();
    expect(queuedB).toHaveBeenCalledTimes(1);
    finishA({ id: 1 });
    await expect(doneA).resolves.toEqual({ id: 1 });
    await vi.advanceTimersByTimeAsync(2_000);
    await expect(doneB).resolves.toEqual({ id: 100, text: "hey" });
    expect([...a.replays, ...b.replays].map((r) => r.opId)).toEqual(["op2"]);
  });

  it("no principal → direct send", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    a.f.setOutboxPrincipal(null);
    const post = vi.fn(async () => ({ id: 1 }));
    await via(a.f, SEND, post, vi.fn());
    expect(log).toEqual([]);
  });

  it.each<[string, () => unknown]>([
    ["transport error", () => new TypeError("Failed to fetch")],
    ["bare 503", () => new RelayError(503, "<html>bad gateway</html>")],
    ["writes_paused", () => new RelayError(503, { detail: { error: "writes_paused" } })],
    ["cell_held", () => new RelayError(409, { detail: { error: "cell_held" } })],
  ])("%s → Waiting to send, then replays the same opId and bytes once the Cell is ready", async (_, error) => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    const queued = vi.fn();
    const done = via(a.f, SEND, async () => { throw error(); }, queued);
    await settle();
    expect(queued).toHaveBeenCalledTimes(1);
    expect(rows.get("op1")?.status).toBe("queued");
    await vi.advanceTimersByTimeAsync(10_000);
    expect(a.replays).toHaveLength(0);
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(2_000);
    await expect(done).resolves.toEqual({ id: 100, text: "hey" });
    expect(a.replays.map((r) => [r.opId, r.request.body])).toEqual([["op1", BODY]]);
    expect(rows.size).toBe(0);
  });

  it("refused (not a queue answer) → error thrown as today, row kept as Not sent for a reload", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    const err = new RelayError(400, { detail: { message: "bad media" } });
    const queued = vi.fn();
    await expect(via(a.f, SEND, async () => { throw err; }, queued)).rejects.toBe(err);
    expect(a.f.isOutboxNotSent(err)).toBe(true);
    expect(queued).not.toHaveBeenCalled();
    expect(rows.get("op1")).toMatchObject({ status: "not-sent", request: { body: BODY }, error: { status: 400 } });
  });

  it("Not sent row too big to store with its error body → kept without the body, request still there", async () => {
    failPut = (v) => !!v.error;
    const a = await tab();
    await a.f.warmOutbox("acct");
    const err = new RelayError(400, { detail: { message: "x".repeat(10) } });
    await expect(via(a.f, SEND, async () => { throw err; }, vi.fn())).rejects.toBe(err);
    await settle();
    expect(rows.get("op1")).toMatchObject({ status: "not-sent", request: { body: BODY } });
    expect(rows.get("op1")?.error).toBeUndefined();
  });

  it("a later send to a fan with a waiting row queues behind it, no direct POST", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    rows.set("op0", stored("op0", { createdAt: Date.now() - 1 }));
    const post = vi.fn(async () => ({ id: 1 }));
    const queued = vi.fn();
    void via(a.f, SEND, post, queued);
    await settle();
    expect(post).not.toHaveBeenCalled();
    expect(queued).toHaveBeenCalled();
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(2_000);
    expect(a.replays.map((r) => r.opId)).toEqual(["op0", "op1"]);
  });
});

describe("flusher: one per browser", () => {
  it("two tabs flushing at once → one POST per opId", async () => {
    rows.set("op1", stored("op1"));
    rows.set("op2", stored("op2", { fan: "acct:10", createdAt: Date.now() + 1 }));
    const a = await tab();
    const b = await tab();
    await Promise.all([a.f.kickOutbox(), b.f.kickOutbox(), a.f.kickOutbox()]);
    await settle();
    expect([...a.replays, ...b.replays].map((r) => r.opId).sort()).toEqual(["op1", "op2"]);
    expect(rows.size).toBe(0);
  });

  it("a live tab's in-flight send is not replayed by the other tab", async () => {
    const a = await tab();
    const b = await tab();
    await a.f.warmOutbox("acct");
    let finish!: (v: unknown) => void;
    const done = via(a.f, SEND, () => new Promise((r) => { finish = r; }), vi.fn());
    await settle();
    expect(rows.get("op1")?.status).toBe("flushing");
    await b.f.kickOutbox();
    expect(b.replays).toHaveLength(0);
    finish({ id: 1 });
    await expect(done).resolves.toEqual({ id: 1 });
  });

  it("a replay in flight holds its op lock: another tab opening the fan does not adopt it", async () => {
    rows.set("op1", stored("op1"));
    const a = await tab();
    const b = await tab();
    let finish!: () => void;
    a.answers.push(() => new Promise((r) => { finish = () => r({ id: 1 }); }));
    const pass = a.f.kickOutbox();
    await settle();
    expect(a.replays).toHaveLength(1);
    expect(rows.get("op1")?.status).toBe("flushing");
    expect(await b.f.savedOutbox("acct", "9")).toEqual([]);
    finish();
    await pass;
    expect(rows.size).toBe(0);
  });

  it("the pass skips a waiting row whose op lock a live sender holds, replays it once free", async () => {
    rows.set("op1", stored("op1"));
    const locks = navigator.locks as unknown as FakeLocks;
    locks.held.add("oi-outbox-op:op1");
    const a = await tab();
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
    expect(rows.get("op1")?.status).toBe("queued");
    locks.held.delete("oi-outbox-op:op1");
    await vi.advanceTimersByTimeAsync(2_000);
    expect(a.replays.map((r) => r.opId)).toEqual(["op1"]);
  });

  it("a send whose tab died mid-POST is replayed after reload", async () => {
    rows.set("op1", stored("op1", { status: "flushing" }));
    const a = await tab();
    await a.f.kickOutbox();
    expect(a.replays.map((r) => r.opId)).toEqual(["op1"]);
  });

  it("a row whose sender got its ACK while the pass read it is not written back or replayed", async () => {
    rows.set("op1", stored("op1", { status: "flushing" }));
    const locks = navigator.locks as unknown as FakeLocks;
    locks.held.add("oi-outbox-op:op1");
    const a = await tab();
    afterGetAll = () => { rows.delete("op1"); locks.held.delete("oi-outbox-op:op1"); };
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
    expect(rows.size).toBe(0);
  });

  it.each(["not-sent", "check-chat"] as const)("a sender that saved %s while the pass read its flushing row → kept outcome not overwritten or replayed", async (status) => {
    rows.set("op1", stored("op1", { status: "flushing" }));
    const locks = navigator.locks as unknown as FakeLocks;
    locks.held.add("oi-outbox-op:op1");
    const a = await tab();
    afterGetAll = () => { rows.set("op1", stored("op1", { status, error: { status: 400, body: null } })); locks.held.delete("oi-outbox-op:op1"); };
    await a.f.kickOutbox();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(a.replays).toHaveLength(0);
    expect(rows.get("op1")).toMatchObject({ status, error: { status: 400 } });
  });

  it("session switches user while a pass waits for the lock → the old user's row is never POSTed", async () => {
    rows.set("op1", stored("op1"));
    const a = await tab();
    const locks = navigator.locks as unknown as FakeLocks;
    let free!: () => void;
    const other = locks.request("oi-outbox", () => new Promise<void>((r) => { free = r; }));
    const pass = a.f.kickOutbox();
    await settle();
    a.f.setOutboxPrincipal("u2:9");
    free();
    await other;
    await pass;
    await vi.advanceTimersByTimeAsync(4_000);
    expect(a.replays).toHaveLength(0);
    expect(rows.get("op1")?.status).toBe("queued");
  });

  it("delete under the lock removes the row and no POST follows", async () => {
    rows.set("op1", stored("op1"));
    const a = await tab();
    const b = await tab();
    await expect(b.f.discardQueued("op1")).resolves.toBe(true);
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
    expect(rows.size).toBe(0);
  });

  it("delete waits for an in-flight replay, then finds nothing to delete", async () => {
    rows.set("op1", stored("op1"));
    const a = await tab();
    let finish!: () => void;
    a.answers.push(() => new Promise((r) => { finish = () => r({ id: 1 }); }));
    const pass = a.f.kickOutbox();
    await settle();
    const del = a.f.discardQueued("op1");
    await settle();
    finish();
    await pass;
    await expect(del).resolves.toBe(false);
    expect(a.replays).toHaveLength(1);
  });

  it("delete on a row the server may be sending → row gone, no replay, the waiter says check the chat", async () => {
    rows.set("op1", stored("op1", { status: "pending-wait", tried: true, waitUntil: Date.now() + 60_000 }));
    const a = await tab();
    const b = await tab();
    const seen = a.f.adoptOutbox("op1")!.catch((e: unknown) => e);
    await settle();
    await expect(b.f.discardQueued("op1")).resolves.toBe(false);
    expect(rows.size).toBe(0);
    const err = await seen;
    expect(a.f.isOutboxDeleted(err)).toBe(false);
    expect(String(err)).toMatch(/check the chat/);
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
  });

  it("a waiting send's promise rejects as deleted when the chatter deletes it in another tab", async () => {
    const a = await tab();
    const b = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    const done = via(a.f, SEND, async () => { throw new RelayError(503, { detail: { error: "writes_paused" } }); }, vi.fn());
    const seen = done.catch((e: unknown) => e);
    await settle();
    await b.f.discardQueued("op1");
    await settle();
    expect(a.f.isOutboxDeleted(await seen)).toBe(true);
  });
});

describe("holdOutbox: saved before the send waits on files or an earlier POST", () => {
  const reload = async (old: Tab) => {
    old.f.setOutboxPrincipal(null);
    vi.stubGlobal("navigator", { ...navigator, locks: new FakeLocks() });
    return tab();
  };
  const SEND2 = { ...SEND, opId: "op2", body: BODY.replace("hey", "two") };

  it("held row: not replayed or adopted by another tab; sent direct when its turn comes", async () => {
    const a = await tab();
    const b = await tab();
    await a.f.warmOutbox("acct");
    const hold = await a.f.holdOutbox(SEND, { uploading: false, at: Date.now() });
    expect(rows.get("op1")).toMatchObject({ status: "queued", request: { body: BODY } });
    await b.f.kickOutbox();
    expect(b.replays).toHaveLength(0);
    expect(await b.f.savedOutbox("acct", "9")).toEqual([]);
    const post = vi.fn(async () => { log.push("post:direct"); return { id: 1 }; });
    await expect(hold!.send(BODY, post, vi.fn(), Date.now())).resolves.toEqual({ id: 1 });
    expect(log.slice(-3)).toEqual(["put:op1:flushing", "post:direct", "delete:op1"]);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(b.replays).toHaveLength(0);
  });

  it("2nd send held behind a 1st still in flight → waits, replayed after the 1st", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    let finish!: (v: unknown) => void;
    const first = via(a.f, SEND, () => new Promise((r) => { finish = r; }), vi.fn());
    await settle();
    vi.advanceTimersByTime(5);
    const hold = await a.f.holdOutbox(SEND2, { uploading: false, at: Date.now() });
    const post = vi.fn(async () => ({ id: 2 }));
    const queued = vi.fn();
    const second = hold!.send(SEND2.body, post, queued, Date.now());
    await settle();
    expect(post).not.toHaveBeenCalled();
    expect(queued).toHaveBeenCalledTimes(1);
    finish({ id: 1 });
    await expect(first).resolves.toEqual({ id: 1 });
    await vi.advanceTimersByTimeAsync(2_000);
    await expect(second).resolves.toEqual({ id: 100, text: "hey" });
    expect(a.replays.map((r) => [r.opId, r.request.body])).toEqual([["op2", SEND2.body]]);
  });

  it("reload while the 2nd send waits behind the 1st → both replay in order", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    void via(a.f, SEND, () => new Promise(() => {}), vi.fn());
    await settle();
    vi.advanceTimersByTime(5);
    await a.f.holdOutbox(SEND2, { uploading: false, at: Date.now() });
    expect(rows.get("op2")?.status).toBe("queued");
    const r = await reload(a);
    expect((await r.f.savedOutbox("acct", "9")).map((x) => x.opId)).toEqual(["op1", "op2"]);
    await r.f.kickOutbox();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(r.replays.map((x) => x.opId)).toEqual(["op1", "op2"]);
  });

  it("reload mid-upload → attach again with its text, never replayed; a live upload is left alone", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    await a.f.holdOutbox(SEND, { uploading: true, at: Date.now() });
    const b = await tab();
    await b.f.kickOutbox();
    expect(rows.get("op1")?.status).toBe("uploading");
    expect(await b.f.savedOutbox("acct", "9")).toEqual([]);
    b.f.setOutboxPrincipal(null);
    const r = await reload(a);
    expect((await r.f.savedOutbox("acct", "9")).map((x) => x.status)).toEqual(["uploading"]);
    await r.f.kickOutbox();
    expect(rows.get("op1")).toMatchObject({ status: "attach-again", request: { body: BODY } });
    await vi.advanceTimersByTimeAsync(2_000);
    expect([...a.replays, ...b.replays, ...r.replays]).toHaveLength(0);
  });

  it("upload done, then queued → the replay carries the body with the uploaded media", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    const hold = await a.f.holdOutbox({ ...SEND, body: "{\"media_files\":[]}" }, { uploading: true, at: Date.now() });
    const done = hold!.send(BODY, async () => { throw new TypeError("Failed to fetch"); }, vi.fn(), Date.now());
    await settle();
    expect(rows.get("op1")).toMatchObject({ status: "queued", request: { body: BODY } });
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(2_000);
    await expect(done).resolves.toEqual({ id: 100, text: "hey" });
    expect(a.replays.map((r) => r.request.body)).toEqual([BODY]);
  });

  it("upload fails → kept as attach again; dropped hold → row gone", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    await (await a.f.holdOutbox(SEND, { uploading: true, at: Date.now() }))!.uploadFailed();
    expect(rows.get("op1")?.status).toBe("attach-again");
    await (await a.f.holdOutbox(SEND2, { uploading: false, at: Date.now() }))!.cancel();
    expect(rows.has("op2")).toBe(false);
  });

  it("Retry after attach again replaces the kept row under the same opId", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    await (await a.f.holdOutbox(SEND, { uploading: true, at: Date.now() }))!.uploadFailed();
    const hold = await a.f.holdOutbox(SEND, { uploading: true, at: Date.now() });
    expect(rows.get("op1")?.status).toBe("uploading");
    await expect(hold!.send(BODY, async () => ({ id: 1 }), vi.fn(), Date.now())).resolves.toEqual({ id: 1 });
    expect(rows.size).toBe(0);
  });

  it("ledger off → saved first, then dropped and posted direct", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: true, ledger: false });
    await a.f.warmOutbox("acct");
    const hold = await a.f.holdOutbox(SEND, { uploading: false, at: Date.now() });
    const post = vi.fn(async () => { log.push("post:direct"); return { id: 1 }; });
    await expect(hold!.send(BODY, post, vi.fn(), Date.now())).resolves.toEqual({ id: 1 });
    expect(log[0]).toBe("put:op1:queued");
    expect(log.at(-1)).toBe("post:direct");
    expect(rows.size).toBe(0);
  });

  it("ledger off, refused → kept as Not sent for a reload, never replayed; a transport failure keeps only its outcome", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: true, ledger: false });
    await a.f.warmOutbox("acct");
    await via(a.f, SEND, async () => { throw up(502, 400); }, vi.fn()).catch(() => {});
    await via(a.f, { ...SEND, opId: "op2" }, async () => { throw new TypeError("network"); }, vi.fn()).catch(() => {});
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(20_000);
    expect(a.replays).toHaveLength(0);
    expect([...rows.keys()]).toEqual(["op1", "op2"]);
    expect(rows.get("op2")).toEqual({ opId: "op2", status: "check-chat", createdAt: expect.any(Number) });
    const reloaded = await tab();
    expect(reloaded.f.isOutboxNotSent(await reloaded.f.adoptOutbox("op1")!.catch((e: unknown) => e))).toBe(true);
  });

  it("ledger off → the saved row is dropped once the probe answers, not left waiting behind an earlier POST", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: true, ledger: false });
    await a.f.warmOutbox("acct");
    const hold = await a.f.holdOutbox(SEND, { uploading: false, at: Date.now() });
    expect(hold).not.toBeNull();
    await settle();
    expect(rows.has("op1")).toBe(false);
    expect((navigator.locks as unknown as FakeLocks).held.has("oi-outbox-op:op1")).toBe(true);
    hold!.end();
  });

  it("saved without waiting on the Cell map or the readiness probe", async () => {
    const a = await tab();
    a.f.setOutboxDeps({ cellNow: () => null, cellOf: () => new Promise(() => {}), readiness: () => new Promise(() => {}) });
    const hold = a.f.holdOutbox(SEND, { uploading: false, at: Date.now() });
    await settle();
    await expect(hold).resolves.not.toBeNull();
    expect(rows.get("op1")?.status).toBe("queued");
  });

  it("IndexedDB stalls → no hold after 1 s (caller posts direct); the late row is deleted under the op lock, never replayed", async () => {
    const a = await tab();
    const b = await tab();
    await a.f.warmOutbox("acct");
    stalledPuts = [];
    let got: unknown = "pending";
    void a.f.holdOutbox(SEND, { uploading: false, at: Date.now() }).then((h) => { got = h; });
    await vi.advanceTimersByTimeAsync(999);
    expect(got).toBe("pending");
    await vi.advanceTimersByTimeAsync(1);
    expect(got).toBeNull();
    const late = stalledPuts;
    stalledPuts = null;
    expect(late).toHaveLength(1);
    late.forEach((go) => go());
    await b.f.kickOutbox();
    await settle();
    expect(log.slice(-2)).toEqual(["put:op1:queued", "delete:op1"]);
    expect(rows.has("op1")).toBe(false);
    await b.f.kickOutbox();
    await vi.advanceTimersByTimeAsync(2_000);
    expect([...a.replays, ...b.replays]).toHaveLength(0);
    expect((navigator.locks as unknown as FakeLocks).held.size).toBe(0);
  });

  it("fan lock busy past 1 s → no hold, the lock waits are withdrawn and nothing is written later", async () => {
    const a = await tab();
    const locks = navigator.locks as unknown as FakeLocks;
    locks.held.add("oi-outbox-fan:acct:9");
    let got: unknown = "pending";
    void a.f.holdOutbox(SEND, { uploading: false, at: Date.now() }).then((h) => { got = h; });
    await vi.advanceTimersByTimeAsync(1_000);
    expect(got).toBeNull();
    expect(locks.queues.get("oi-outbox-fan:acct:9")).toEqual([]);
    expect(locks.held.has("oi-outbox-op:op1")).toBe(false);
    locks.held.delete("oi-outbox-fan:acct:9");
    await settle();
    expect(rows.has("op1")).toBe(false);
  });

  it("IndexedDB unavailable → no hold (caller posts direct), lock not kept", async () => {
    vi.stubGlobal("indexedDB", { open: () => { throw new Error("blocked"); } });
    const a = await tab();
    await expect(a.f.holdOutbox(SEND, { uploading: false, at: Date.now() })).resolves.toBeNull();
    expect((navigator.locks as unknown as FakeLocks).held.size).toBe(0);
  });

  it("end() without a send frees the op lock: the saved row replays; ending twice is safe", async () => {
    const a = await tab();
    const b = await tab();
    await a.f.warmOutbox("acct");
    const hold = (await a.f.holdOutbox(SEND, { uploading: false, at: Date.now() }))!;
    await b.f.kickOutbox();
    expect(b.replays).toHaveLength(0);
    hold.end();
    hold.end();
    await settle();
    await b.f.kickOutbox();
    expect(b.replays.map((r) => r.opId)).toEqual(["op1"]);
  });
});

describe("reload: saved rows for the open fan", () => {
  it("lists this fan's waiting rows, skipping live in-flight sends, other fans and other principals", async () => {
    rows.set("op1", stored("op1"));
    rows.set("op2", stored("op2", { status: "flushing" }));
    rows.set("op3", stored("op3", { fan: "acct:10" }));
    rows.set("op4", stored("op4", { principal: "u2:9" }));
    rows.set("op5", stored("op5", { status: "flushing", createdAt: Date.now() - 5 }));
    (navigator.locks as unknown as FakeLocks).held.add("oi-outbox-op:op2");
    const a = await tab();
    expect((await a.f.savedOutbox("acct", "9")).map((r) => r.opId)).toEqual(["op5", "op1"]);
  });

  it("adopting a row that already finished elsewhere says check the chat; a row this tab already waits on is not adopted twice", async () => {
    const a = await tab();
    const seen = a.f.adoptOutbox("gone")!.catch((e: unknown) => e);
    await settle();
    expect(String(await seen)).toMatch(/check the chat/);
    rows.set("op1", stored("op1"));
    expect(a.f.adoptOutbox("op1")).not.toBeNull();
    expect(a.f.adoptOutbox("op1")).toBeNull();
  });
});

describe("replay gates", () => {
  it("waits for ready and ledger:on; looks the Cell up again per replay", async () => {
    rows.set("op1", stored("op1"));
    rows.set("op2", stored("op2", { fan: "acct:10", createdAt: Date.now() + 1 }));
    const a = await tab();
    a.readiness.set("c1", { ready: true, ledger: false });
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
    a.readiness.set("c1", { ready: true, ledger: true });
    a.cells.length = 0;
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(2);
    expect(a.cells).toEqual(["c1", "c1"]);
  });

  it("another tab switched the browser login → the old login's row is held, not replayed under the new cookie", async () => {
    rows.set("op1", stored("op1"));
    const a = await tab();
    a.who = { login: "u2", agencyOf: () => "u2" };
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
    expect(rows.get("op1")?.status).toBe("queued");
    a.who = null;
    await vi.advanceTimersByTimeAsync(2_500);
    expect(a.replays).toHaveLength(0);
    a.who = { login: "u1", agencyOf: () => "u1" };
    await vi.advanceTimersByTimeAsync(2_500);
    expect(a.replays).toHaveLength(1);
  });

  it("chatter's Creator moved to another of the chatter's agencies → row held, other fans still replay", async () => {
    const CHATTER = "chatter:c1:";
    rows.set("op1", stored("op1", { principal: CHATTER, request: { ...SEND, employeeId: null, agency: "agA" } }));
    rows.set("op2", stored("op2", { fan: "acct2:9", principal: CHATTER, request: { ...SEND, accountId: "acct2", employeeId: null, agency: "agA" } }));
    const a = await tab();
    a.f.setOutboxPrincipal(CHATTER);
    a.who = { login: "chatter:c1", agencyOf: (acc) => (acc === "acct" ? "agB" : "agA") };
    await a.f.kickOutbox();
    expect(a.replays.map((r) => r.opId)).toEqual(["op2"]);
    expect(rows.get("op1")?.status).toBe("queued");
    await vi.advanceTimersByTimeAsync(MAX_AGE_MS + 4_000);
    expect(a.replays.map((r) => r.opId)).toEqual(["op2"]);
    expect([...rows.keys()]).toEqual(["op1"]);
    expect(rows.get("op1")?.status).toBe("not-sent");
  });

  it("asks the server who is logged in once per pass, not once per row", async () => {
    rows.set("op1", stored("op1"));
    rows.set("op2", stored("op2", { fan: "acct:10" }));
    rows.set("op3", stored("op3", { fan: "acct:11", request: { ...SEND, agency: "agX" } }));
    const a = await tab();
    const identity = vi.fn(async () => a.who);
    a.f.setOutboxDeps({ identity });
    await a.f.kickOutbox();
    expect(a.replays.map((r) => r.opId)).toEqual(["op1", "op2"]);
    expect(identity).toHaveBeenCalledOnce();
  });

  it("send without a known agency → direct, nothing saved", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    const post = vi.fn(async () => ({ id: 1 }));
    await via(a.f, { ...SEND, agency: null }, post, vi.fn());
    expect(post).toHaveBeenCalledOnce();
    expect(log).toEqual([]);
  });

  it("other principal's rows are never replayed, ended or deleted", async () => {
    rows.set("op1", stored("op1", { principal: "u2:9", createdAt: Date.now() - MAX_AGE_MS - 1 }));
    rows.set("op2", stored("op2", { principal: "u2:9", fan: "acct:10" }));
    const a = await tab();
    await a.f.kickOutbox();
    await vi.advanceTimersByTimeAsync(4_000);
    expect(a.replays).toHaveLength(0);
    expect([rows.get("op1")?.status, rows.get("op2")?.status]).toEqual(["queued", "queued"]);
    expect(log).toEqual([]);
  });

  it.each<[string, () => unknown, boolean]>([
    ["writes_paused (never reached OF) → not sent, retryable, no made-up server error",
      () => new RelayError(503, { detail: { error: "writes_paused" } }), false],
    ["transport error (may have reached OF) → check the chat", () => new TypeError("x"), true],
  ])("Creator dropped from the live map while a row waits, first POST %s", async (_, first, checkChat) => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    const seen = via(a.f, SEND, async () => { throw first(); }, vi.fn()).catch((e: unknown) => e);
    await settle();
    expect(rows.get("op1")?.status).toBe("queued");
    a.cellOf = () => null;
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(MAX_AGE_MS + 4_000);
    expect(a.replays).toHaveLength(0);
    expect(rows.get("op1")?.status).toBe(checkChat ? "check-chat" : "not-sent");
    const err = await seen;
    expect(err).not.toBeInstanceOf(RelayError);
    expect(a.f.isOutboxNotSent(err)).toBe(!checkChat);
    expect(String(err).includes("check the chat")).toBe(checkChat);
  });

  it("rows older than the age limit are not sent", async () => {
    rows.set("op1", stored("op1", { createdAt: Date.now() - MAX_AGE_MS - 1 }));
    const a = await tab();
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
    expect(rows.get("op1")?.status).toBe("not-sent");
  });

  it.each<[string, Partial<StoredRow>, (f: Flusher, e: unknown) => boolean, string[]]>([
    ["never reached a server → not sent, listed for its chat", {}, (f, e) => f.isOutboxNotSent(e), ["op1"]],
    ["tried → check the chat, outcome only, not listed", { tried: true }, (f, e) => f.isOutboxCheckChat(e), []],
  ])("a row that ends with nobody listening is kept: %s", async (_, extra, is, listed) => {
    rows.set("op1", stored("op1", { createdAt: Date.now() - MAX_AGE_MS - 1, ...extra }));
    const a = await tab();
    await a.f.kickOutbox();
    expect(rows.has("op1")).toBe(true);
    const b = await tab();
    const saved = await b.f.savedOutbox("acct", "9");
    expect(saved.map((r) => r.opId)).toEqual(listed);
    const err = await b.f.adoptOutbox("op1")!.catch((e: unknown) => e);
    expect(is(b.f, err)).toBe(true);
    await settle();
    expect(rows.get("op1")?.status).toBe(extra.tried ? "check-chat" : "not-sent");
  });

  it("a row that ages out while the Cell or login is looked up is not POSTed, then ends Not sent", async () => {
    rows.set("op1", stored("op1", { createdAt: Date.now() - MAX_AGE_MS + 500 }));
    const a = await tab();
    a.f.setOutboxDeps({ readiness: async () => { vi.setSystemTime(Date.now() + 1_000); return { ready: true, ledger: true }; } });
    const seen = a.f.adoptOutbox("op1")!.catch((e: unknown) => e);
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(a.f.isOutboxNotSent(await seen)).toBe(true);
    expect(a.replays).toHaveLength(0);
  });
});

const up = (status: number, upstream_status: unknown, extra: object = {}) =>
  new RelayError(status, { detail: { upstream_status, upstream_body: "x", ...extra } });

describe("relay answer table", () => {
  it.each<[string, () => unknown, Outcome]>([
    ["503 read timeout", () => up(503, "timeout"), "not-sent"],
    ["504 send_window_expired", () => up(504, "send_window_expired"), "not-sent"],
    ["502 send_budget_spent", () => up(502, "send_budget_spent"), "not-sent"],
    ["403 refused_by_relay", () => up(403, "refused_by_relay"), "not-sent"],
    ["502 OF refusal", () => up(502, 400), "not-sent"],
    ["502 OF 5xx", () => up(502, 503), "not-sent"],
    ["502 proxy_unreachable", () => up(502, "proxy_unreachable"), "not-sent"],
    ["504 upstream timeout", () => up(504, "timeout"), "not-sent"],
    ["502 network", () => up(502, "network"), "not-sent"],
    ["503 FastAPI string detail", () => new RelayError(503, { detail: "Service Unavailable" }), "not-sent"],
    ["502 empty detail object", () => new RelayError(502, { detail: {} }), "not-sent"],
    ["503 signed_pool_busy", () => up(503, "signed_pool_busy"), "queue"],
    ["503 session_retired", () => up(503, "session_retired"), "queue"],
    ["bare 502 no body", () => new RelayError(502, null), "queue"],
    ["bare 503 html", () => new RelayError(503, "<html>bad gateway</html>"), "queue"],
    ["bare 504 text", () => new RelayError(504, "upstream timed out"), "queue"],
    ["bare 502 json without detail", () => new RelayError(502, { message: "bad gateway" }), "queue"],
    ["transport", () => new TypeError("Failed to fetch"), "queue"],
    ["503 writes_paused", () => new RelayError(503, { detail: { error: "writes_paused" } }), "queue"],
    ["409 cell_held", () => new RelayError(409, { detail: { error: "cell_held" } }), "queue"],
    ["409 op_pending", () => new RelayError(409, { detail: { error: "op_pending" } }), "wait"],
    ["409 op_uncertain", () => new RelayError(409, { detail: { error: "op_uncertain" } }), "check-chat"],
    ["502 op_state uncertain", () => new RelayError(502, { detail: { op_state: "uncertain" } }), "check-chat"],
    ["504 relay timeout op_state uncertain", () => up(504, "timeout", { op_state: "uncertain" }), "check-chat"],
  ])("%s", async (_, err, want) => {
    const a = await tab();
    expect(classifyAnswer(a.f.answerOf(err()))).toBe(want);
  });

  it("relay refusal on the first POST → error thrown at once, row kept as Not sent", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    const err = up(502, 400);
    const queued = vi.fn();
    await expect(via(a.f, SEND, async () => { throw err; }, queued)).rejects.toBe(err);
    expect(a.f.isOutboxNotSent(err)).toBe(true);
    expect(queued).not.toHaveBeenCalled();
    expect(rows.get("op1")?.status).toBe("not-sent");
  });

  it("replayed row refused by OF → not sent with the relay reason, no retry storm", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    a.answers.push(() => { throw up(502, 400, { upstream_body: "fan blocked you" }); });
    const done = via(a.f, SEND, async () => { throw new RelayError(503, { detail: { error: "writes_paused" } }); }, vi.fn());
    const seen = done.catch((e: unknown) => e);
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(2_000);
    const err = await seen;
    expect(err).toBeInstanceOf(RelayError);
    expect((err as RelayError).status).toBe(502);
    expect((err as RelayError).body).toEqual({ detail: { upstream_status: 400, upstream_body: "fan blocked you" } });
    expect(a.f.isOutboxNotSent(err)).toBe(true);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(a.replays).toHaveLength(1);
    expect(rows.get("op1")?.status).toBe("not-sent");
  });

  it("a refusal nobody heard keeps the server's reason for the chat that adopts it", async () => {
    rows.set("op1", stored("op1"));
    const a = await tab();
    a.answers.push(() => { throw new RelayError(400, { detail: { message: "media gone" } }); });
    await a.f.kickOutbox();
    expect(rows.get("op1")?.status).toBe("not-sent");
    const err = await a.f.adoptOutbox("op1")!.catch((e: unknown) => e);
    expect(err).toBeInstanceOf(RelayError);
    expect((err as RelayError).status).toBe(400);
  });

  it("ended rows past the keep limit are dropped for every principal and never adopted", async () => {
    const old = Date.now() - KEEP_ENDED_MS - 1;
    rows.set("op1", stored("op1", { status: "not-sent", createdAt: old }));
    rows.set("op2", stored("op2", { status: "check-chat", createdAt: old, principal: "u2:9" }));
    rows.set("op3", stored("op3", { status: "not-sent", createdAt: Date.now() - KEEP_ENDED_MS + 60_000 }));
    const a = await tab();
    expect((await a.f.savedOutbox("acct", "9")).map((r) => r.opId)).toEqual(["op3"]);
    await a.f.kickOutbox();
    expect([...rows.keys()]).toEqual(["op3"]);
  });

  it("tried row whose Creator moved to another Cell → check the chat, never replayed to the new Cell", async () => {
    rows.set("op1", stored("op1", { tried: true }));
    const a = await tab();
    a.readiness.set("c2", { ready: true, ledger: true });
    a.cellOf = () => "c2";
    const seen = a.f.adoptOutbox("op1")!.catch((e: unknown) => e);
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
    expect(a.f.isOutboxCheckChat(await seen)).toBe(true);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(a.replays).toHaveLength(0);
  });
});

describe("replay timeout", () => {
  it("a stalled replay POST is cut at 30 s, stays queued for the same opId, and frees the lock", async () => {
    vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
      const c = new AbortController();
      setTimeout(() => c.abort(new DOMException("signal timed out", "TimeoutError")), ms);
      return c.signal;
    });
    const posts: string[] = [];
    vi.stubGlobal("fetch", vi.fn((_url: string, init?: RequestInit) => new Promise<Response>((_, reject) => {
      posts.push(new Headers(init?.headers).get("X-Op-Id") ?? "");
      init?.signal?.addEventListener("abort", () => reject(init.signal!.reason));
    })));
    rows.set("op1", stored("op1"));
    vi.resetModules();
    const f = await import("./outboxFlusher");
    f.setOutboxDeps({
      cellNow: () => "c1", cellOf: async () => "c1", readiness: async () => ({ ready: true, ledger: true }),
      identity: async () => ({ login: "u1", agencyOf: () => "u1" }),
    });
    f.setOutboxPrincipal(PRINCIPAL);
    const pass = f.kickOutbox();
    await vi.advanceTimersByTimeAsync(29_000);
    expect(rows.get("op1")?.status).toBe("flushing");
    await vi.advanceTimersByTimeAsync(1_000);
    await pass;
    expect(rows.get("op1")).toMatchObject({ status: "queued", tried: true });
    await expect(f.discardQueued("op1")).resolves.toBe(false);
    expect(posts).toEqual(["op1"]);
  });
});

describe("ledger fault table", () => {
  it("lost ACK → the replay returns the stored result, sent once", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: true, ledger: true });
    await a.f.warmOutbox("acct");
    const stored200 = { id: 55, text: "hey" };
    a.answers.push(() => stored200);
    const done = via(a.f, SEND, async () => { throw new TypeError("network lost"); }, vi.fn());
    await vi.advanceTimersByTimeAsync(2_000);
    await expect(done).resolves.toEqual(stored200);
    expect(a.replays).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(a.replays).toHaveLength(1);
  });

  it("op_pending → waits, then replays", async () => {
    rows.set("op1", stored("op1"));
    const a = await tab();
    a.answers.push(() => { throw new RelayError(409, { detail: { error: "op_pending" } }); });
    await a.f.kickOutbox();
    expect(rows.get("op1")?.status).toBe("pending-wait");
    await vi.advanceTimersByTimeAsync(PENDING_WAIT_MS - 1);
    expect(a.replays).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(a.replays).toHaveLength(2);
    expect(rows.size).toBe(0);
  });

  it.each<[string, () => RelayError]>([
    ["op_conflict", () => new RelayError(409, { detail: { error: "op_conflict" } })],
    ["op_uncertain", () => new RelayError(409, { detail: { error: "op_uncertain", op_state: "uncertain" } })],
    ["uncertain op_state", () => new RelayError(502, { detail: { op_state: "uncertain" } })],
  ])("%s → check the chat, never replayed again", async (_, answer) => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    a.answers.push(() => { throw answer(); });
    const done = via(a.f, SEND, async () => { throw new TypeError("x"); }, vi.fn());
    const seen = done.catch((e: unknown) => e);
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(2_000);
    const err = await seen;
    expect(err).toBeInstanceOf(Error);
    expect(err).not.toBeInstanceOf(RelayError);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(a.replays).toHaveLength(1);
    expect(rows.get("op1")?.status).toBe("check-chat");
  });

  it("Creator moved → re-looked-up Cell gets the replay once it is ready", async () => {
    rows.set("op1", stored("op1"));
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    a.readiness.set("c2", { ready: true, ledger: true });
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(0);
    a.cellOf = () => "c2";
    await vi.advanceTimersByTimeAsync(2_000);
    expect(a.replays.map((r) => r.request.body)).toEqual([BODY]);
  });

  it.each<[string, () => RelayError]>([
    ["400", () => new RelayError(400, { detail: { message: "media gone" } })],
    ["stale_cell_gen", () => new RelayError(409, { detail: { error: "stale_cell_gen" } })],
  ])("%s after a transport error → check the chat, not a retryable failure", async (_, answer) => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    a.answers.push(() => { throw answer(); });
    const done = via(a.f, SEND, async () => { throw new TypeError("x"); }, vi.fn());
    const seen = done.catch((e: unknown) => e);
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(2_000);
    const err = await seen;
    expect(err).not.toBeInstanceOf(RelayError);
    expect(String(err)).toMatch(/check the chat/);
    expect(a.replays).toHaveLength(1);
  });

  it("dead tab's in-flight row refused on replay → check the chat", async () => {
    rows.set("op1", stored("op1", { status: "flushing" }));
    const a = await tab();
    const seen = a.f.adoptOutbox("op1")!.catch((e: unknown) => e);
    a.answers.push(() => { throw new RelayError(409, { detail: { error: "stale_cell_gen" } }); });
    await a.f.kickOutbox();
    expect(String(await seen)).toMatch(/check the chat/);
  });

  it("not sent by the server → the waiting send rejects with the relay error", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    a.answers.push(() => { throw new RelayError(400, { detail: { message: "media gone" } }); });
    const done = via(a.f, SEND, async () => { throw new RelayError(503, { detail: { error: "writes_paused" } }); }, vi.fn());
    const seen = done.catch((e: unknown) => e);
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(2_000);
    const err = await seen;
    expect(err).toBeInstanceOf(RelayError);
    expect((err as RelayError).status).toBe(400);
  });
});

describe("kept outcome rows: a not-sent / check-chat ending with no tab waiting", () => {
  async function keptNotSent(): Promise<Tab> {
    rows.set("op1", stored("op1"));
    const a = await tab();
    a.answers.push(() => { throw up(502, 400, { upstream_body: "fan blocked you" }); });
    await a.f.kickOutbox();
    return a;
  }

  it("keeps the request text and the outcome", async () => {
    await keptNotSent();
    expect(rows.get("op1")).toMatchObject({
      status: "not-sent", request: { body: BODY }, error: { status: 502, body: { detail: { upstream_status: 400 } } },
    });
  });

  it.each<[string, () => Promise<void>]>([
    ["never replayed", async () => {
      const a = await keptNotSent();
      await vi.advanceTimersByTimeAsync(20_000);
      await a.f.kickOutbox();
      expect(a.replays).toHaveLength(1);
      expect(rows.get("op1")?.status).toBe("not-sent");
    }],
    ["counts as finished: listed for the open fan, does not hold back a new send to that fan", async () => {
      const a = await keptNotSent();
      expect((await a.f.savedOutbox("acct", "9")).map((r) => r.opId)).toEqual(["op1"]);
      const post = vi.fn(async () => ({ id: 2 }));
      const queued = vi.fn();
      await expect(via(a.f, { ...SEND, opId: "op2" }, post, queued)).resolves.toEqual({ id: 2 });
      expect(queued).not.toHaveBeenCalled();
    }],
    ["keyed by opId: adopting it in a reopened tab shows Not sent with the relay reason; the row stays", async () => {
      await keptNotSent();
      rows.set("op9", stored("op9", { status: "check-chat", tried: true }));
      const b = await tab();
      const err = await b.f.adoptOutbox("op1")!.catch((e: unknown) => e);
      expect(err).toBeInstanceOf(RelayError);
      expect((err as RelayError).status).toBe(502);
      expect(b.f.isOutboxNotSent(err)).toBe(true);
      await settle();
      expect([...rows.keys()].sort()).toEqual(["op1", "op9"]);
    }],
    ["shown once per tab: reopening the fan in the tab that showed it does not adopt it again", async () => {
      await keptNotSent();
      const b = await tab();
      await b.f.adoptOutbox("op1")!.catch(() => {});
      expect(b.f.adoptOutbox("op1")).toBeNull();
    }],
    ["a waiter whose chat closed consumes it → a reload still shows Not sent", async () => {
      rows.set("op1", stored("op1"));
      const a = await tab();
      const offscreen = a.f.adoptOutbox("op1")!.catch((e: unknown) => e);
      a.answers.push(() => { throw up(502, 400); });
      await a.f.kickOutbox();
      expect(a.f.isOutboxNotSent(await offscreen)).toBe(true);
      await settle();
      const reloaded = await tab();
      expect((await reloaded.f.savedOutbox("acct", "9")).map((r) => r.opId)).toEqual(["op1"]);
      expect(reloaded.f.isOutboxNotSent(await reloaded.f.adoptOutbox("op1")!.catch((e: unknown) => e))).toBe(true);
    }],
    ["Retry with the same opId replaces it: saved and sent again, nothing left on 200", async () => {
      const a = await keptNotSent();
      log.length = 0;
      const post = vi.fn(async () => { log.push("post:direct"); return { id: 2 }; });
      await expect(via(a.f, SEND, post, vi.fn())).resolves.toEqual({ id: 2 });
      expect(log).toEqual(["put:op1:queued", "put:op1:flushing", "post:direct", "delete:op1"]);
      expect(rows.size).toBe(0);
    }],
    ["check-chat kept row adopted → check the chat", async () => {
      rows.set("op1", stored("op1", { status: "flushing" }));
      const a = await tab();
      a.answers.push(() => { throw new RelayError(409, { detail: { error: "stale_cell_gen" } }); });
      await a.f.kickOutbox();
      expect(rows.get("op1")?.status).toBe("check-chat");
      const b = await tab();
      expect(String(await b.f.adoptOutbox("op1")!.catch((e: unknown) => e))).toMatch(/check the chat/);
      await settle();
      expect(rows.get("op1")?.status).toBe("check-chat");
    }],
    ["refused direct send: never replayed, not re-adopted in its own tab, shown Not sent after a reload", async () => {
      const a = await tab();
      await a.f.warmOutbox("acct");
      await via(a.f, SEND, async () => { throw up(502, 400); }, vi.fn()).catch(() => {});
      await vi.advanceTimersByTimeAsync(20_000);
      await a.f.kickOutbox();
      expect(a.replays).toHaveLength(0);
      expect(a.f.adoptOutbox("op1")).toBeNull();
      const reloaded = await tab();
      expect((await reloaded.f.savedOutbox("acct", "9")).map((r) => r.opId)).toEqual(["op1"]);
      const err = await reloaded.f.adoptOutbox("op1")!.catch((e: unknown) => e);
      expect(reloaded.f.isOutboxNotSent(err)).toBe(true);
      expect((err as RelayError).status).toBe(502);
    }],
    ["direct send ending check-chat: kept, adopted after a reload as check the chat", async () => {
      const a = await tab();
      await a.f.warmOutbox("acct");
      await via(a.f, SEND, async () => { throw new RelayError(409, { detail: { error: "op_uncertain" } }); }, vi.fn()).catch(() => {});
      expect(rows.get("op1")?.status).toBe("check-chat");
      const reloaded = await tab();
      expect(String(await reloaded.f.adoptOutbox("op1")!.catch((e: unknown) => e))).toMatch(/check the chat/);
      expect(reloaded.replays).toHaveLength(0);
    }],
    ["deleted on dismiss", async () => {
      const a = await keptNotSent();
      await a.f.discardQueued("op1");
      expect(rows.size).toBe(0);
    }],
    ["deleted on TTL by an idle tab, no later kick needed", async () => {
      await keptNotSent();
      await vi.advanceTimersByTimeAsync(KEEP_ENDED_MS - 1_000);
      expect(rows.get("op1")?.status).toBe("not-sent");
      await vi.advanceTimersByTimeAsync(1_001);
      expect(rows.size).toBe(0);
    }],
    ["a waiter in another tab gets it; the row stays for dismiss or TTL", async () => {
      rows.set("op1", stored("op1"));
      const a = await tab();
      const b = await tab();
      const seen = b.f.adoptOutbox("op1")!.catch((e: unknown) => e);
      a.answers.push(() => { throw up(502, 400); });
      await a.f.kickOutbox();
      await settle();
      expect(b.f.isOutboxNotSent(await seen)).toBe(true);
      expect(rows.get("op1")?.status).toBe("not-sent");
    }],
  ])("%s", async (_, run) => { await run(); });
});

describe("lost ack: an uncertain ending keeps no send text, ids or error body", () => {
  const LOST = () => new RelayError(502, {
    detail: { upstream_status: "network", upstream_body: "curl: (52) Empty reply", op_state: "uncertain", op_id: "op1" },
  });
  const LOST_NO_LEDGER = () => new RelayError(502, { detail: { upstream_status: "network", upstream_body: "curl: (52) Empty reply" } });
  const BARE_500 = () => new RelayError(500, "Internal Server Error: curl: (52) Empty reply");
  const outcomeOnly = (opId: string) => {
    const row = rows.get(opId) as unknown as Record<string, unknown>;
    expect(Object.keys(row).sort()).toEqual(["createdAt", "opId", "status"]);
    expect(row.status).toBe("check-chat");
    expect(JSON.stringify(row)).not.toMatch(/hey|acct|Empty reply|"9"/);
  };

  it.each<[string, (a: Tab) => Promise<void>]>([
    ["first POST through the saved row", async (a) => {
      await a.f.warmOutbox("acct");
      await expect(via(a.f, SEND, async () => { throw LOST(); }, vi.fn())).rejects.toSatisfy(a.f.isOutboxCheckChat);
    }],
    ["replay of a queued row", async (a) => {
      rows.set("op1", stored("op1"));
      a.answers.push(() => { throw LOST(); });
      await a.f.kickOutbox();
    }],
    ["direct send (ledger off)", async (a) => {
      a.readiness.set("c1", { ready: true, ledger: false });
      await a.f.warmOutbox("acct");
      await via(a.f, SEND, async () => { throw LOST(); }, vi.fn()).catch(() => {});
    }],
    ["direct send (ledger off), 502 network without op_state", async (a) => {
      a.readiness.set("c1", { ready: true, ledger: false });
      await a.f.warmOutbox("acct");
      await via(a.f, SEND, async () => { throw LOST_NO_LEDGER(); }, vi.fn()).catch(() => {});
    }],
    ["direct send (ledger off), plain 500 with no relay body", async (a) => {
      a.readiness.set("c1", { ready: true, ledger: false });
      await a.f.warmOutbox("acct");
      await via(a.f, SEND, async () => { throw BARE_500(); }, vi.fn()).catch(() => {});
    }],
    ["tried row aged out", async (a) => {
      rows.set("op1", stored("op1", { tried: true, createdAt: Date.now() - MAX_AGE_MS - 1 }));
      await a.f.kickOutbox();
    }],
  ])("%s → only opId, status and createdAt stay", async (_, run) => {
    const a = await tab();
    await run(a);
    await settle();
    outcomeOnly("op1");
    expect(log).not.toContain("put:op1:not-sent");
    const posted = a.replays.length;
    await a.f.kickOutbox();
    expect(a.replays).toHaveLength(posted);
    expect((await a.f.savedOutbox("acct", "9"))).toEqual([]);
    const reloaded = await tab();
    expect(reloaded.f.isOutboxCheckChat(await reloaded.f.adoptOutbox("op1")!.catch((e: unknown) => e))).toBe(true);
  });

  it("an old-shape check-chat row with its request is stripped on the next pass; running again changes nothing", async () => {
    rows.set("op1", stored("op1", { status: "check-chat", tried: true, error: { status: 502, body: { detail: { upstream_body: "Empty reply" } } } }));
    rows.set("op2", stored("op2", { status: "not-sent" }));
    const a = await tab();
    expect((await a.f.savedOutbox("acct", "9")).map((r) => r.opId)).toEqual(["op2"]);
    await a.f.kickOutbox();
    outcomeOnly("op1");
    expect(rows.get("op2")).toMatchObject({ status: "not-sent", request: { body: BODY } });
    log.length = 0;
    await a.f.kickOutbox();
    expect(log).toEqual([]);
    outcomeOnly("op1");
    expect(a.replays).toHaveLength(0);
  });

  it("a request-less row is never re-POSTed or retried", async () => {
    rows.set("op1", { opId: "op1", status: "check-chat", createdAt: Date.now() } as StoredRow);
    rows.set("op2", { opId: "op2", status: "queued", createdAt: Date.now() } as StoredRow);
    const a = await tab();
    await a.f.kickOutbox();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(a.replays).toHaveLength(0);
    expect([...rows.keys()]).toEqual(["op1"]);
    await expect(a.f.discardQueued("op1")).resolves.toBe(true);
    expect(rows.size).toBe(0);
  });

  it("a send not yet POSTed keeps its text across a reload and replays it", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    void via(a.f, SEND, async () => { throw new RelayError(503, { detail: { error: "writes_paused" } }); }, vi.fn()).catch(() => {});
    await vi.advanceTimersByTimeAsync(0);
    expect(rows.get("op1")).toMatchObject({ status: "queued", request: { body: BODY, accountId: "acct", fanId: "9" } });
    const reloaded = await tab();
    expect((await reloaded.f.savedOutbox("acct", "9")).map((r) => r.request.body)).toEqual([BODY]);
    await reloaded.f.kickOutbox();
    expect(reloaded.replays.map((r) => r.request.body)).toEqual([BODY]);
  });

  it.each<[string, (a: Tab) => Promise<void>]>([
    ["first POST through the saved row", async (a) => {
      await a.f.warmOutbox("acct");
      await expect(via(a.f, SEND, async () => { throw LOST(); }, vi.fn())).rejects.toSatisfy(a.f.isOutboxCheckChat);
    }],
    ["replay of a queued row", async (a) => {
      rows.set("op1", stored("op1"));
      a.answers.push(() => { throw LOST(); });
      await a.f.kickOutbox();
    }],
  ])("the terminal rewrite fails (%s) → the request is dropped, a later pass re-POSTs nothing", async (_, run) => {
    failPut = (v) => v.status === "check-chat";
    const a = await tab();
    await run(a);
    await settle();
    expect(rows.has("op1")).toBe(false);
    failPut = null;
    const posted = a.replays.length;
    const b = await tab();
    await b.f.kickOutbox();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(a.replays.length + b.replays.length).toBe(posted);
  });

  it("a legacy direct-send not-sent row whose error reads as may-have-sent is never listed and becomes outcome-only", async () => {
    const legacy = stored("op1", {
      status: "not-sent", error: { status: 502, body: { detail: { upstream_status: "network", upstream_body: "curl: (52) Empty reply" } } },
    });
    delete legacy.cell;
    rows.set("op1", legacy);
    const a = await tab();
    expect(await a.f.savedOutbox("acct", "9")).toEqual([]);
    await a.f.kickOutbox();
    outcomeOnly("op1");
    expect(a.replays).toHaveLength(0);
  });

  it.each<[string, (a: Tab) => Promise<void>]>([
    ["first POST through the saved row", async (a) => {
      await a.f.warmOutbox("acct");
      await expect(via(a.f, SEND, async () => { throw LOST(); }, vi.fn())).rejects.toSatisfy(a.f.isOutboxCheckChat);
    }],
    ["replay of a queued row", async (a) => {
      rows.set("op1", stored("op1"));
      a.answers.push(() => { throw LOST(); });
      await a.f.kickOutbox();
    }],
  ])("both cleanup writes abort (%s) → this page never POSTs the op again", async (_, run) => {
    failPut = (v) => v.status === "check-chat";
    failDelete = (k) => k === "op1";
    const a = await tab();
    await run(a);
    await settle();
    const posted = a.replays.length;
    failPut = null;
    failDelete = null;
    await a.f.kickOutbox();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(a.replays).toHaveLength(posted);
    expect(await a.f.savedOutbox("acct", "9")).toEqual([]);
  });

  it("an outcome-only row expires after 7 days in an idle tab", async () => {
    rows.set("op1", { opId: "op1", status: "check-chat", createdAt: Date.now() } as StoredRow);
    const a = await tab();
    await a.f.kickOutbox();
    expect(rows.has("op1")).toBe(true);
    await vi.advanceTimersByTimeAsync(KEEP_ENDED_MS + 2);
    expect(rows.has("op1")).toBe(false);
  });

  it("the cross-tab message for a may-have-sent ending carries no error body", async () => {
    const sent: unknown[] = [];
    const post = FakeChannel.prototype.postMessage;
    vi.spyOn(FakeChannel.prototype, "postMessage").mockImplementation(function (this: FakeChannel, d: unknown) {
      sent.push(d);
      post.call(this, d);
    });
    rows.set("op1", stored("op1"));
    const a = await tab();
    a.answers.push(() => { throw LOST(); });
    await a.f.kickOutbox();
    expect(sent).toEqual([{ opId: "op1", outcome: "check-chat" }]);
  });

  it("same session: after a may-have-sent ending, reopening the chat neither lists nor re-adopts the send (its bubble stays in memory)", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    await expect(via(a.f, SEND, async () => { throw LOST(); }, vi.fn())).rejects.toSatisfy(a.f.isOutboxCheckChat);
    await settle();
    expect(await a.f.savedOutbox("acct", "9")).toEqual([]);
    expect(a.f.adoptOutbox("op1")).toBeNull();
  });
});
