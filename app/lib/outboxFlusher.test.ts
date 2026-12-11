import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KEEP_ENDED_MS, MAX_AGE_MS, PENDING_WAIT_MS } from "@/lib/outbox";
import { RelayError } from "@/lib/relay";
import type { StoredRow } from "@/lib/outboxStore";

const shared = vi.hoisted(() => ({ relay: null as unknown }));
vi.mock("@/lib/relay", async (orig) => (shared.relay ??= await orig()) as object);

type Flusher = typeof import("./outboxFlusher");
type Handler = (() => void) | null;

const rows = new Map<string, StoredRow>();
const log: string[] = [];
let afterGetAll: (() => void) | null = null;

function stubIndexedDB() {
  const db = {
    onclose: null as Handler,
    createObjectStore: () => {},
    transaction() {
      const request = (run: () => unknown) => {
        const req = { result: undefined as unknown, error: null };
        queueMicrotask(() => { req.result = run(); tx.oncomplete?.(); });
        return req;
      };
      const tx = {
        oncomplete: null as Handler, onerror: null as Handler, onabort: null as Handler, error: null,
        objectStore: () => ({
          put: (v: StoredRow) => request(() => { log.push(`put:${v.opId}:${v.status}`); rows.set(v.opId, structuredClone(v)); }),
          get: (k: string) => request(() => structuredClone(rows.get(k))),
          getAll: () => request(() => {
            const out = [...rows.values()].map((r) => structuredClone(r));
            const hook = afterGetAll;
            afterGetAll = null;
            hook?.();
            return out;
          }),
          delete: (k: string) => request(() => { log.push(`delete:${k}`); rows.delete(k); }),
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
    const opts = (typeof a === "function" ? {} : a) as { ifAvailable?: boolean };
    const cb = (typeof a === "function" ? a : b) as (lock: unknown) => Promise<T>;
    if (this.held.has(name)) {
      if (opts.ifAvailable) return cb(null);
      await new Promise<void>((r) => { this.queues.set(name, [...(this.queues.get(name) ?? []), r]); });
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

beforeEach(() => {
  vi.useFakeTimers();
  rows.clear();
  log.length = 0;
  afterGetAll = null;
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

describe("sendVia: save before sending", () => {
  it("writes the row to IndexedDB before the POST leaves, drops it on 200", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    const post = vi.fn(async () => { log.push("post:direct"); return { id: 1 }; });
    await expect(a.f.sendVia(SEND, post, vi.fn())).resolves.toEqual({ id: 1 });
    expect(log).toEqual(["put:op1:flushing", "post:direct", "delete:op1"]);
    expect(rows.size).toBe(0);
  });

  it("stores the exact request bytes and the principal", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    let seen: StoredRow | undefined;
    await a.f.sendVia(SEND, async () => { seen = rows.get("op1"); return { id: 1 }; }, vi.fn());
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
  ])("%s → direct send, nothing saved", async (_, arrange) => {
    const a = await tab();
    arrange(a);
    if (!_.startsWith("ledger unknown")) await a.f.warmOutbox("acct");
    const post = vi.fn(async () => ({ id: 1 }));
    await a.f.sendVia(SEND, post, vi.fn());
    expect(post).toHaveBeenCalledTimes(1);
    expect(log).toEqual([]);
  });

  it("a tab opened while its Cell is down still saves before POSTing once ledger:on was seen", async () => {
    const before = await tab();
    await before.f.warmOutbox("acct");
    const a = await tab();
    a.readiness.delete("c1");
    const post = vi.fn(async () => { log.push("post:direct"); throw new TypeError("Failed to fetch"); });
    const queued = vi.fn();
    void a.f.sendVia(SEND, post, queued);
    await settle();
    expect(log.slice(0, 2)).toEqual(["put:op1:flushing", "post:direct"]);
    expect(queued).toHaveBeenCalledTimes(1);
    expect(rows.get("op1")?.status).toBe("queued");
  });

  it("first send in a cold tab probes the Cell before choosing direct vs saved", async () => {
    const a = await tab();
    const post = vi.fn(async () => { log.push("post:direct"); return { id: 1 }; });
    await a.f.sendVia(SEND, post, vi.fn());
    expect(log).toEqual(["put:op1:flushing", "post:direct", "delete:op1"]);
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
    const doneA = a.f.sendVia(SEND, postA, vi.fn());
    const doneB = b.f.sendVia({ ...SEND, opId: "op2" }, postB, queuedB);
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
    await a.f.sendVia(SEND, post, vi.fn());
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
    const done = a.f.sendVia(SEND, async () => { throw error(); }, queued);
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

  it("refused (not a queue answer) → row dropped, error thrown as today", async () => {
    const a = await tab();
    await a.f.warmOutbox("acct");
    const err = new RelayError(400, { detail: { message: "bad media" } });
    const queued = vi.fn();
    await expect(a.f.sendVia(SEND, async () => { throw err; }, queued)).rejects.toBe(err);
    expect(queued).not.toHaveBeenCalled();
    expect(rows.size).toBe(0);
  });

  it("a later send to a fan with a waiting row queues behind it, no direct POST", async () => {
    const a = await tab();
    a.readiness.set("c1", { ready: false, ledger: true });
    await a.f.warmOutbox("acct");
    rows.set("op0", stored("op0", { createdAt: Date.now() - 1 }));
    const post = vi.fn(async () => ({ id: 1 }));
    const queued = vi.fn();
    void a.f.sendVia(SEND, post, queued);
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
    const done = a.f.sendVia(SEND, () => new Promise((r) => { finish = r; }), vi.fn());
    await settle();
    expect(rows.get("op1")?.status).toBe("flushing");
    await b.f.kickOutbox();
    expect(b.replays).toHaveLength(0);
    finish({ id: 1 });
    await expect(done).resolves.toEqual({ id: 1 });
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
    const done = a.f.sendVia(SEND, async () => { throw new RelayError(503, { detail: { error: "writes_paused" } }); }, vi.fn());
    const seen = done.catch((e: unknown) => e);
    await settle();
    await b.f.discardQueued("op1");
    await settle();
    expect(a.f.isOutboxDeleted(await seen)).toBe(true);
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
    await a.f.sendVia({ ...SEND, agency: null }, post, vi.fn());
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
    const seen = a.f.sendVia(SEND, async () => { throw first(); }, vi.fn()).catch((e: unknown) => e);
    await settle();
    expect(rows.get("op1")?.status).toBe("queued");
    a.cellOf = () => null;
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(MAX_AGE_MS + 4_000);
    expect(a.replays).toHaveLength(0);
    expect(rows.size).toBe(0);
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
  });

  it.each<[string, Partial<StoredRow>, (f: Flusher, e: unknown) => boolean]>([
    ["never reached a server → not sent", {}, (f, e) => f.isOutboxNotSent(e)],
    ["tried → check the chat", { tried: true }, (f, e) => f.isOutboxCheckChat(e)],
  ])("a row that ends with nobody listening is kept until its chat opens: %s", async (_, extra, is) => {
    rows.set("op1", stored("op1", { createdAt: Date.now() - MAX_AGE_MS - 1, ...extra }));
    const a = await tab();
    await a.f.kickOutbox();
    expect(rows.has("op1")).toBe(true);
    const b = await tab();
    const saved = await b.f.savedOutbox("acct", "9");
    expect(saved.map((r) => r.opId)).toEqual(["op1"]);
    const err = await b.f.adoptOutbox("op1")!.catch((e: unknown) => e);
    expect(is(b.f, err)).toBe(true);
    await settle();
    expect(rows.size).toBe(0);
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
    const done = a.f.sendVia(SEND, async () => { throw new TypeError("network lost"); }, vi.fn());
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
    const done = a.f.sendVia(SEND, async () => { throw new TypeError("x"); }, vi.fn());
    const seen = done.catch((e: unknown) => e);
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(2_000);
    const err = await seen;
    expect(err).toBeInstanceOf(Error);
    expect(err).not.toBeInstanceOf(RelayError);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(a.replays).toHaveLength(1);
    expect(rows.size).toBe(0);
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
    const done = a.f.sendVia(SEND, async () => { throw new TypeError("x"); }, vi.fn());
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
    const done = a.f.sendVia(SEND, async () => { throw new RelayError(503, { detail: { error: "writes_paused" } }); }, vi.fn());
    const seen = done.catch((e: unknown) => e);
    a.readiness.set("c1", { ready: true, ledger: true });
    await vi.advanceTimersByTimeAsync(2_000);
    const err = await seen;
    expect(err).toBeInstanceOf(RelayError);
    expect((err as RelayError).status).toBe(400);
  });
});
