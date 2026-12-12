import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { memoryStore, type OutboxStore } from "./perfOutbox";

type Ev = { v?: number; kind: string; opId: string; seq?: number; fgMs?: number; cell?: string; accountId?: string; meta?: Record<string, unknown> };
type Body = { docId?: string; actor?: unknown; principal?: string; appVersion?: string; parentTabId?: string | null; events: Ev[] };
type Reply = { status?: number; body?: unknown; retryAfter?: number; delay?: number };
type Post = { at: number; url: string; keepalive: boolean; body: Body; ok: boolean };

const T0 = 1_767_225_600_000;
let store: OutboxStore;
let server: "old" | "new";
let down: boolean;
let replies: Reply[];
let always: Reply | null;
let posts: Post[];
let rows: Map<string, number>;
let live: Set<string>;
let visibility: DocumentVisibilityState;

const docOf = (b: Body) => b.docId ?? (b.events[0]?.meta?.docId as string | undefined);
const isV2 = (p: Post) => "docId" in p.body;

function fakeFetch(url: string, init: RequestInit) {
  const body = JSON.parse(String(init.body)) as Body;
  const mine = live.has(docOf(body) ?? "");
  if (down && mine) {
    posts.push({ at: Date.now() - T0, url, keepalive: init.keepalive === true, body, ok: false });
    return Promise.reject(new TypeError("Failed to fetch"));
  }
  const r = (mine && (always ?? replies.shift())) || {};
  const n = body.events.length;
  const auto = server === "new" && "docId" in body
    ? { ok: true, v: 2, accepted: n, dup: 0, rejected: 0, unscoped: 0, capture: true }
    : { ok: true, inserted: n };
  const status = r.status ?? 200;
  const reply = r.body ?? auto;
  if (mine && status === 200) {
    const doc = docOf(body);
    for (const e of body.events) {
      const key = `${doc}:${e.seq ?? e.meta?.seq}`;
      rows.set(key, Math.min(1, (rows.get(key) ?? 0) + 1));
    }
  }
  if (mine) {
    const ok = status === 200 && (reply as { v?: number }).v === 2 && !("dropped" in (reply as object));
    posts.push({ at: Date.now() - T0, url, keepalive: init.keepalive === true, body, ok });
  }
  const headers = new Headers(r.retryAfter != null ? { "Retry-After": String(r.retryAfter) } : {});
  const res = { status, headers, json: async () => reply };
  return r.delay ? new Promise((ok) => setTimeout(() => ok(res), r.delay)) : Promise.resolve(res);
}

async function boot() {
  vi.resetModules();
  vi.doMock("./perfOutbox", async (orig) => ({ ...(await orig<typeof import("./perfOutbox")>()), idbStore: () => store }));
  await import("./perfV2Runtime");
  const perf = await import("./perfLog");
  const { setPerfIdentity } = await import("./perfIdentity");
  const docId = perf.perfSnapshot()[0].meta?.docId as string;
  live.add(docId);
  const sent = () => posts.filter((p) => docOf(p.body) === docId);
  const v2 = () => sent().filter(isV2).flatMap((p) => p.body.events);
  const many = (n: number, kind = "chat.list") => {
    const ops: string[] = [];
    for (let i = 0; i < n; i++) {
      ops.push(perf.perfOpId(kind));
      perf.perfLog(ops[i], kind, "requested");
    }
    return ops;
  };
  return { ...perf, setPerfIdentity, docId, sent, v2, many };
}

const run = (ms: number) => vi.advanceTimersByTimeAsync(ms);

async function signIn(p: Awaited<ReturnType<typeof boot>>) {
  p.setPerfIdentity("chatter", "7");
  await run(10_000);
}

beforeEach(() => {
  vi.useFakeTimers({ now: T0 });
  vi.stubGlobal("fetch", vi.fn(fakeFetch));
  store = memoryStore();
  server = "new";
  down = false;
  replies = [];
  always = null;
  posts = [];
  rows = new Map();
  live = new Set();
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
  sessionStorage.clear();
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
  vi.doUnmock("./perfOutbox");
  Reflect.deleteProperty(document, "visibilityState");
  Reflect.deleteProperty(navigator, "sendBeacon");
});

it("old Control: existing kinds go in today's shape, new kinds wait; a v:2 hello releases them", async () => {
  vi.stubEnv("NEXT_PUBLIC_BUILD_ID", T0.toString(36));
  server = "old";
  const p = await boot();
  await signIn(p);
  p.many(3);
  p.perfLog(p.perfOpId("inbox.creator"), "inbox.creator", "done", { accountId: "10", outcome: "rows", fgMs: 120, cell: "s02" });
  await run(10_000);
  const legacy = p.sent().filter((s) => !isV2(s));
  expect(legacy.flatMap((s) => s.body.events.map((e) => e.kind))).toEqual(["chat.list", "chat.list", "chat.list"]);
  expect(legacy.every((s) => !s.keepalive)).toBe(true);
  expect(legacy.every((s) => "actor" in s.body && s.body.events.every((e) => !("v" in e)))).toBe(true);
  expect(p.sent().filter(isV2).map((s) => s.body.events.map((e) => e.kind))).toEqual([["capture.stats"]]);

  server = "new";
  await run(60_000);
  const v2 = p.sent().filter(isV2);
  expect(v2.every((s) => !s.keepalive)).toBe(true);
  expect(Object.keys(v2[1].body)).toEqual(["tabId", "docId", "parentTabId", "appVersion", "principal", "sentAt", "events"]);
  expect(v2[1].body).toMatchObject({ docId: p.docId, principal: "c:7", appVersion: T0.toString(36) });
  const okEvents = p.sent().filter((s) => s.ok).flatMap((s) => s.body.events);
  const kinds = okEvents.map((e) => e.kind);
  expect(new Set(okEvents.filter((e) => e.kind === "capture.stats").map((e) => e.seq)).size).toBe(2);
  expect(kinds).toEqual(expect.arrayContaining(["tab", "tab.vis", "inbox.creator"]));
  const ic = p.v2().find((e) => e.kind === "inbox.creator");
  expect(ic).toMatchObject({ v: 2, fgMs: 120, cell: "s02", accountId: "10", meta: { accountId: "10", outcome: "rows", fgMs: 120 } });
  expect(ic?.meta).not.toHaveProperty("cell");
  expect(ic?.meta).not.toHaveProperty("docId");
  expect(p.v2().every((e) => e.v === 2 && Number.isInteger(e.seq))).toBe(true);
});

it("a wait logged before the Cell map loads is sent with its Creator's Cell; unplaced Creators get none", async () => {
  const p = await boot();
  await signIn(p);
  p.perfLog(p.perfOpId("wait.inbox.grey"), "wait.inbox.grey", "start", { accountId: "10" });
  p.perfLog(p.perfOpId("wait.inbox.grey"), "wait.inbox.grey", "start", { accountId: "11" });
  p.perfLog(p.perfOpId("wait.inbox.grey"), "wait.inbox.grey", "start", { accountId: "12", cell: "s03" });
  const { relay } = await import("./relay");
  const { loadCellMap } = await import("./cellMap");
  vi.spyOn(relay, "get").mockResolvedValue({ actor: "u", grant_gen: 1, placement_gen: 1, cells: ["s02"], control: "s01",
    accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "onlyfans", account_id: "12", cell: "s02" }] });
  await loadCellMap();
  await run(10_000);
  const grey = p.v2().filter((e) => e.kind === "wait.inbox.grey");
  expect(grey.map((e) => [e.accountId, e.cell])).toEqual([["10", "s02"], ["11", undefined], ["12", "s03"]]);
});

it("reload mid-outage before the hello: the old document's events are sent once, with its own envelope", async () => {
  const [verA, verB] = [T0, T0 + 86_400_000].map((t) => t.toString(36));
  vi.stubEnv("NEXT_PUBLIC_BUILD_ID", verA);
  sessionStorage.setItem("chatterly:perf-parent-tab-id", "parent-a");
  down = true;
  const a = await boot();
  await signIn(a);
  const ops = a.many(20);
  const send = a.perfOpId("chat.send");
  a.perfLog(send, "chat.send", "done", { confirmed: true, hasMedia: false });
  ops.push(send);
  await run(10_000);
  await run(5_000);
  const seqOf = new Map(a.perfSnapshot().filter((e) => ops.includes(e.opId)).map((e) => [e.opId, e.meta?.seq]));
  vi.clearAllTimers();
  vi.setSystemTime(T0 + 25_000);

  vi.stubEnv("NEXT_PUBLIC_BUILD_ID", verB);
  sessionStorage.removeItem("chatterly:perf-parent-tab-id");
  const b = await boot();
  down = false;
  await signIn(b);
  await run(70_000);
  const stored = posts.filter((s) => s.ok && s.body.docId === a.docId).flatMap((s) => s.body.events);
  const counts = ops.map((op) => stored.filter((e) => e.opId === op && e.seq === seqOf.get(op)).length);
  expect(counts).toEqual(ops.map(() => 1));
  expect(stored.find((e) => e.opId === send)?.meta).toMatchObject({ confirmed: true });
  const replays = posts.filter((s) => s.ok && s.body.docId === a.docId);
  expect(replays.every((s) => s.body.appVersion === verA && s.body.parentTabId === "parent-a")).toBe(true);
});

it("tab.vis on every visibility change; unload send on hide keeps events; capture.stats once a minute with seqHigh", async () => {
  const p = await boot();
  await signIn(p);
  visibility = "hidden";
  document.dispatchEvent(new Event("visibilitychange"));
  const calls = p.sent().filter((s) => s.keepalive);
  expect(calls).toHaveLength(1);
  expect(new TextEncoder().encode(JSON.stringify(calls[0].body)).length).toBeLessThanOrEqual(48 * 1024);
  expect(calls[0].body.events.map((e) => [e.kind, e.meta?.state]).filter(([k]) => k !== "tab.machine")).toEqual([["tab.vis", "hidden"]]);
  visibility = "visible";
  document.dispatchEvent(new Event("visibilitychange"));
  await run(180_000);
  const vis = new Map(p.v2().filter((e) => e.kind === "tab.vis").map((e) => [e.seq, e.meta?.state]));
  expect([...vis.values()]).toEqual(["visible", "hidden", "visible"]);
  const firstSent = new Map<number | undefined, number>();
  for (const s of p.sent().filter(isV2)) {
    for (const e of s.body.events) if (e.kind === "capture.stats" && !firstSent.has(e.seq)) firstSent.set(e.seq, s.at);
  }
  expect([...firstSent.values()]).toEqual([10_000, 70_000, 130_000, 190_000]);
  const evs = p.v2().filter((e) => e.kind === "capture.stats");
  expect(evs.every((e) => e.meta?.seqHigh === e.seq)).toBe(true);
});

it("legacy → v2 mid-document: next capture.stats carries v2FromSeq = first v2 seq", async () => {
  server = "old";
  const p = await boot();
  await signIn(p);
  p.many(5);
  server = "new";
  await run(60_000);
  const [first] = p.many(1);
  await run(60_000);
  const seq = p.v2().find((e) => e.opId === first)?.seq;
  expect(seq).toEqual(expect.any(Number));
  const stats = p.v2().filter((e) => e.kind === "capture.stats");
  expect(stats.at(-1)?.meta?.v2FromSeq).toBe(seq);
  expect(p.sent().filter((s) => !isV2(s)).flatMap((s) => s.body.events).filter((e) => e.kind === "chat.list")).toHaveLength(5);
});

it("server rejected / dropped:principal: events deleted, counts in the next capture.stats", async () => {
  const p = await boot();
  await signIn(p);
  replies.push({ body: { ok: true, v: 2, accepted: 8, dup: 0, rejected: 2, unscoped: 0, capture: true } });
  const ops = p.many(10);
  await run(10_000);
  replies.push({ body: { ok: true, v: 2, dropped: "principal", droppedPrincipal: 5, capture: true } });
  ops.push(...p.many(5));
  await run(10_000);
  await run(50_000);
  expect(ops.map((op) => p.sent().flatMap((s) => s.body.events).filter((e) => e.opId === op).length)).toEqual(ops.map(() => 1));
  const rows = await store.list();
  expect(rows.flatMap((r) => r.value.events).filter((e) => ops.includes(e.opId))).toEqual([]);
  const stats = p.v2().filter((e) => e.kind === "capture.stats").at(-1);
  expect(stats?.meta).toMatchObject({ rejected: 2, droppedPrincipal: 5 });
});

it("50 tabs firing online together: first retries spread over at least 10 s", async () => {
  const tabs: Awaited<ReturnType<typeof boot>>[] = [];
  for (let i = 0; i < 50; i++) tabs.push(await boot());
  for (const t of tabs) t.setPerfIdentity("chatter", "7");
  await run(20_000);
  for (const t of tabs) t.many(1);
  always = { status: 503, body: { ok: false }, retryAfter: 30 };
  await run(10_000);
  const failedAt = Date.now() - T0;
  always = null;
  expect(tabs.every((t) => t.sent().some((s) => s.at === failedAt && !s.ok))).toBe(true);
  window.dispatchEvent(new Event("online"));
  await run(5 * 60_000);
  const first = tabs.map((t) => t.sent().find((s) => s.at > failedAt)?.at ?? Number.NaN);
  expect(first.every((at) => at >= failedAt + 30_000)).toBe(true);
  expect(Math.max(...first) - Math.min(...first)).toBeGreaterThanOrEqual(10_000);
});

it("hide and show during a Retry-After wait send nothing early", async () => {
  const p = await boot();
  await signIn(p);
  vi.spyOn(Math, "random").mockReturnValue(0);
  replies.push({ status: 503, body: { ok: false }, retryAfter: 120 });
  const ops = p.many(5);
  await run(10_000);
  const failed = p.sent().length;
  visibility = "hidden";
  document.dispatchEvent(new Event("visibilitychange"));
  visibility = "visible";
  document.dispatchEvent(new Event("visibilitychange"));
  await run(100_000);
  expect(p.sent().filter((s) => s.keepalive)).toEqual([]);
  expect(p.sent().length).toBe(failed);
  await run(60_000);
  expect(p.sent().filter((s) => s.ok).flatMap((s) => s.body.events).filter((e) => ops.includes(e.opId))).toHaveLength(5);
});

it("a span started by one chatter and finished under another is not stored for the second", async () => {
  const p = await boot();
  await signIn(p);
  const op = p.perfOpId("chat.open");
  p.perfLog(op, "chat.open", "requested");
  p.setPerfIdentity("chatter", "8");
  p.perfLog(op, "chat.open", "done");
  await run(70_000);
  const asB = p.sent().filter((s) => s.body.principal === "c:8").flatMap((s) => s.body.events);
  const rows = (await store.list()).filter((r) => r.key.startsWith("c:8:")).flatMap((r) => r.value.events);
  expect([...asB, ...rows].filter((e) => e.opId === op)).toEqual([]);
  expect(asB.filter((e) => e.kind === "capture.stats").at(-1)?.meta?.drops).toBeGreaterThanOrEqual(1);
});

it("a send painted as one chatter and settled under another is not stored for the second", async () => {
  const p = await boot();
  await signIn(p);
  const sp = await import("./sendPerf");
  const send = sp.startSendPerf("301", false, false, -7);
  sp.sendPerfPainted(-7);
  p.setPerfIdentity("chatter", "8");
  sp.sendPerfDone(send, "a1b2c3d4e5");
  await run(70_000);
  const asB = p.sent().filter((s) => s.body.principal === "c:8").flatMap((s) => s.body.events);
  const rows = (await store.list()).filter((r) => r.key.startsWith("c:8:")).flatMap((r) => r.value.events);
  expect(send.opId).not.toBe("");
  expect([...asB, ...rows].filter((e) => e.opId === send.opId)).toEqual([]);
});

it("a v2 event carries its rid top-level, not in meta", async () => {
  const p = await boot();
  await signIn(p);
  const op = p.perfOpId("chat.send");
  p.perfLog(op, "chat.send", "requested", { accountId: "301", hasMedia: false, retry: false });
  p.perfLog(op, "chat.send", "done", { accountId: "301", confirmed: false, outcome: "transport", rid: "a1b2c3d4e5" });
  await run(10_000);
  const done = p.v2().find((e) => e.opId === op && (e as { phase?: string }).phase === "done") as Ev & { rid?: string };
  expect(done?.rid).toBe("a1b2c3d4e5");
  expect(done?.meta).not.toHaveProperty("rid");
});

it("free-text opId or accountId never reaches the outbox", async () => {
  const p = await boot();
  await signIn(p);
  p.perfLog("jane doe:1:x", "chat.open", "done");
  p.perfLog("chat.open:1:abcdefgh", "chat.open", "done");
  const ok = p.perfOpId("inbox.creator");
  p.perfLog(ok, "inbox.creator", "done", { accountId: "jane doe <3", outcome: "rows" });
  await run(6_000);
  const stored = (await store.list()).flatMap((r) => r.value.events);
  await run(10_000);
  const all = [...stored, ...p.v2()];
  expect(all.map((e) => e.opId)).not.toEqual(expect.arrayContaining(["jane doe:1:x"]));
  expect(all.map((e) => e.opId)).not.toEqual(expect.arrayContaining(["chat.open:1:abcdefgh"]));
  const ic = all.filter((e) => e.opId === ok);
  expect(ic.length).toBeGreaterThan(0);
  expect(ic.every((e) => e.accountId === undefined && e.meta?.accountId === undefined)).toBe(true);
});

it("a legacy batch failing after capture:false is not queued again", async () => {
  const p = await boot();
  p.many(1);
  p.setPerfIdentity("chatter", "7");
  replies.push(
    { body: { ok: true, v: 2, accepted: 1, dup: 0, rejected: 0, unscoped: 0, capture: false } },
    { status: 503, body: { ok: false }, delay: 1_000 },
  );
  p.many(3);
  await run(10_000);
  expect(p.sent().filter((s) => !isV2(s))).toHaveLength(2);
  await run(30_000);
  expect(p.sent().filter((s) => s.at > 10_000)).toEqual([]);
});

it("repeated hides during a 502 backoff send each event at most once at unload", async () => {
  const p = await boot();
  await signIn(p);
  always = { status: 502, body: { ok: false } };
  const ops = p.many(5);
  await run(10_000);
  expect(p.sent().filter((s) => s.body.events.some((e) => ops.includes(e.opId))).length).toBeGreaterThan(0);
  const hideShow = () => {
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true }));
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
  };
  hideShow();
  hideShow();
  ops.push(...p.many(1));
  hideShow();
  hideShow();
  const seqs = p.sent().filter((s) => s.keepalive).flatMap((s) => s.body.events.map((e) => e.seq));
  expect(new Set(seqs).size).toBe(seqs.length);
  const sentOps = p.sent().filter((s) => s.keepalive).flatMap((s) => s.body.events).filter((e) => ops.includes(e.opId));
  expect(sentOps).toHaveLength(6);
});

it("online after a 503 Retry-After: no retry before Retry-After, then sent once", async () => {
  const p = await boot();
  await signIn(p);
  vi.spyOn(Math, "random").mockReturnValue(0);
  replies.push({ status: 503, body: { ok: false }, retryAfter: 120 });
  const ops = p.many(5);
  await run(10_000);
  const failed = p.sent().length;
  window.dispatchEvent(new Event("online"));
  await run(119_000);
  expect(p.sent().filter((s) => s.body.events.some((e) => ops.includes(e.opId)))).toHaveLength(1);
  expect(p.sent().length).toBe(failed);
  await run(40_000);
  const ok = p.sent().filter((s) => s.ok).flatMap((s) => s.body.events).filter((e) => ops.includes(e.opId));
  expect(ok).toHaveLength(5);
});

it("capture:false empties the outbox, stops queueing and the observers", async () => {
  const disconnect = vi.fn();
  class FakeObserver {
    static supportedEntryTypes = ["event"];
    observe = vi.fn();
    disconnect = disconnect;
    takeRecords = () => [];
  }
  vi.stubGlobal("PerformanceObserver", FakeObserver);
  const p = await boot();
  await signIn(p);
  replies.push({ body: { ok: true, v: 2, accepted: 10, dup: 0, rejected: 0, unscoped: 0, capture: false } });
  p.many(10);
  await run(10_000);
  expect(disconnect).toHaveBeenCalled();
  const later = p.many(10);
  await run(30_000);
  expect((await store.list()).map((r) => r.key)).toEqual(["c:7:capture-off"]);
  expect(p.sent().flatMap((s) => s.body.events).filter((e) => later.includes(e.opId))).toEqual([]);
});

it("legacy batch in flight across the v:2 hello: no legacy resend after the switch, one server row each", async () => {
  const p = await boot();
  p.setPerfIdentity("chatter", "7");
  replies.push({}, { status: 503, body: { ok: false }, delay: 1_000 });
  const ops = p.many(3);
  await run(10_000);
  await run(30_000);
  expect(p.sent().filter((s) => !isV2(s) && s.at > 10_000)).toEqual([]);
  const keys = p.perfSnapshot().filter((e) => ops.includes(e.opId)).map((e) => `${p.docId}:${e.meta?.seq}`);
  expect(keys.map((k) => rows.get(k))).toEqual([1, 1, 1]);
});

it("capture.stats drops count only events nothing sends", async () => {
  server = "old";
  const p = await boot();
  await signIn(p);
  p.perfLog("a:1:x", "chat.list", "requested");
  p.perfLog("jane doe:1:x", "inbox.creator", "done");
  await run(10_000);
  server = "new";
  await run(60_000);
  expect(p.v2().filter((e) => e.kind === "capture.stats").at(-1)?.meta?.drops).toBe(1);
});

it("pagehide before the runtime loads persists early events and the next document delivers them", async () => {
  const a = await boot();
  a.setPerfIdentity("chatter", "7");
  const send = a.perfOpId("chat.send");
  a.perfLog(send, "chat.send", "done", { confirmed: true, hasMedia: false });
  window.dispatchEvent(new Event("pagehide"));
  vi.clearAllTimers();

  const b = await boot();
  await signIn(b);
  await run(10_000);
  const delivered = posts.filter((s) => s.ok && s.body.docId === a.docId).flatMap((s) => s.body.events);
  expect(delivered.map((e) => e.kind)).toEqual(expect.arrayContaining(["tab", "tab.vis", "chat.send"]));
  expect(delivered.find((e) => e.opId === send)?.meta).toMatchObject({ confirmed: true });
});

it("closing a tab before the runtime loads delivers its early events when a new tab signs in", async () => {
  const a = await boot();
  a.setPerfIdentity("chatter", "7");
  const send = a.perfOpId("chat.send");
  a.perfLog(send, "chat.send", "done", { confirmed: true, hasMedia: false });
  window.dispatchEvent(new Event("pagehide"));
  vi.clearAllTimers();

  sessionStorage.clear();
  const b = await boot();
  await signIn(b);
  await run(70_000);
  const delivered = posts.filter((s) => s.ok && s.body.docId === a.docId).flatMap((s) => s.body.events);
  expect(delivered.map((e) => e.kind)).toEqual(expect.arrayContaining(["tab", "tab.vis", "chat.send"]));
  expect(delivered.find((e) => e.opId === send)?.meta).toMatchObject({ confirmed: true });
});

it("hiding early, returning, logging while the server is down, then pagehide delivers the later event on next load", async () => {
  const a = await boot();
  a.setPerfIdentity("chatter", "7");
  visibility = "hidden";
  document.dispatchEvent(new Event("visibilitychange"));
  visibility = "visible";
  document.dispatchEvent(new Event("visibilitychange"));
  await run(10_000);

  down = true;
  const later = a.perfOpId("chat.send");
  a.perfLog(later, "chat.send", "done", { confirmed: true, hasMedia: false });
  window.dispatchEvent(new Event("pagehide"));
  await run(0);
  vi.clearAllTimers();
  vi.setSystemTime(T0 + 11_000);

  down = false;
  const b = await boot();
  await signIn(b);
  await run(70_000);
  const delivered = posts.filter((s) => s.ok && s.body.docId === a.docId).flatMap((s) => s.body.events);
  expect(delivered.some((e) => e.opId === later)).toBe(true);
});

it("switching chatter 7 to 8 before the runtime loads drops 7's queued events instead of posting them under 8", async () => {
  const p = await boot();
  p.setPerfIdentity("chatter", "7");
  const op7 = p.perfOpId("chat.send");
  p.perfLog(op7, "chat.send", "done", { confirmed: true, hasMedia: false });
  p.setPerfIdentity("chatter", "8");
  const op8 = p.perfOpId("chat.send");
  p.perfLog(op8, "chat.send", "done", { confirmed: true, hasMedia: false });
  await run(10_000);
  await run(30_000);
  const postedUnder8 = posts.filter((s) => isV2(s) && s.body.principal === "c:8").flatMap((s) => s.body.events);
  expect(postedUnder8.some((e) => e.opId === op7)).toBe(false);
  expect(postedUnder8.some((e) => e.opId === op8)).toBe(true);
});

it("adopted early stash writes to a disjoint chunk key range so it never overwrites the origin tab's :0 chunk", async () => {
  const a = await boot();
  a.setPerfIdentity("chatter", "7");
  const opEarly = a.perfOpId("chat.send");
  a.perfLog(opEarly, "chat.send", "done", { confirmed: true, hasMedia: false });
  window.dispatchEvent(new Event("pagehide"));
  vi.clearAllTimers();

  const opOrigin = "chat.send:origin:1";
  await store.apply([{
    key: `c:7:${a.docId}:0`,
    value: {
      savedAt: 0,
      firstAt: Date.now(),
      events: [{ opId: opOrigin, kind: "chat.send", phase: "done", ts: Date.now(), tabId: "t-origin", meta: { docId: a.docId, seq: 99 } }],
    },
  }], []);

  down = true;
  const b = await boot();
  b.setPerfIdentity("chatter", "7");
  await run(10_000);
  const keys = (await store.list()).map((r) => r.key);
  expect(keys).toContain(`c:7:${a.docId}:0`);
  expect(keys).toContain(`c:7:${a.docId}:1000000`);

  down = false;
  await run(70_000);
  const delivered = posts.filter((s) => s.ok && s.body.docId === a.docId).flatMap((s) => s.body.events);
  expect(delivered.some((e) => e.opId === opOrigin)).toBe(true);
  expect(delivered.some((e) => e.opId === opEarly)).toBe(true);
});

it("origin tab drops early events already adopted by another tab instead of sending them twice", async () => {
  const idleCbs: (() => void)[] = [];
  vi.stubGlobal("requestIdleCallback", (cb: () => void) => { idleCbs.push(cb); return idleCbs.length; });
  vi.stubGlobal("cancelIdleCallback", () => {});

  const a = await boot();
  a.setPerfIdentity("chatter", "7");
  const opEarly = a.perfOpId("chat.send");
  a.perfLog(opEarly, "chat.send", "done", { confirmed: true, hasMedia: false });
  visibility = "hidden";
  document.dispatchEvent(new Event("visibilitychange"));
  const runAIdle = idleCbs.splice(0);
  vi.clearAllTimers();
  vi.setSystemTime(T0 + 65_000);

  down = true;
  sessionStorage.clear();
  const b = await boot();
  b.setPerfIdentity("chatter", "7");
  idleCbs.splice(0).forEach((fn) => fn());
  await run(10_000);

  runAIdle.forEach((fn) => fn());
  await run(10_000);

  down = false;
  await run(70_000);
  const posted = posts.filter((s) => s.ok && s.body.docId === a.docId).flatMap((s) => s.body.events);
  expect(posted.filter((e) => e.opId === opEarly)).toHaveLength(1);
});

it("chat.send carrying the send split never takes the legacy shape", async () => {
  server = "old";
  const p = await boot();
  await signIn(p);
  p.perfLog(p.perfOpId("chat.send"), "chat.send", "done", { accountId: "301", totalMs: 400 });
  p.perfLog(p.perfOpId("chat.send"), "chat.send", "done", { accountId: "301", totalMs: 400, holdMs: 3 });
  await run(10_000);
  const legacy = p.sent().filter((s) => !isV2(s)).flatMap((s) => s.body.events);
  expect(legacy.filter((e) => e.kind === "chat.send").map((e) => e.meta?.holdMs)).toEqual([undefined]);
});

it("legacy drops are exactly the fields an old server would reject or lose", async () => {
  const p = await boot();
  expect(p.LEGACY_DROPS).toEqual({
    tab: ["reloadCause", "ua"], "chat.list": ["status", "upMs", "upCalls", "laneMs", "signMs", "rid"], "chat.messages": ["upMs", "upCalls", "laneMs", "signMs", "rid"],
    "chat.open": ["warm", "warmedBy", "inputDelayMs", "upMs", "upCalls", "laneMs", "signMs", "rid"],
    "chat.send": [
      "confirmed", "rid", "holdMs", "queueMs", "preIdbMs", "netMs", "postIdbMs", "reconcileMs", "path", "inputDelayMs",
      "heapUsedMb", "heapLimitMb", "translateMs", "checkMs", "mediaWaitMs", "handoffMs", "busyMs", "stallMs", "queueOn",
    ],
    "interaction.slow": [], "vault.open": ["rid"], "vault.lists": [], "vault.media": [],
    "wall.media": [], "wait.inbox.grey": [],
  });
});

it("chat.list status and chat.open inputDelayMs never take the legacy shape", async () => {
  server = "old";
  const p = await boot();
  await signIn(p);
  p.perfLog(p.perfOpId("chat.list"), "chat.list", "error", { accountId: "301", status: 502 });
  p.perfLog(p.perfOpId("chat.open"), "chat.open", "done", { accountId: "301", inputDelayMs: 14 });
  p.perfLog(p.perfOpId("chat.open"), "chat.open", "done", { accountId: "301" });
  await run(10_000);
  const legacy = p.sent().filter((s) => !isV2(s)).flatMap((s) => s.body.events);
  const rows = legacy.filter((e) => e.kind === "chat.list" || e.kind === "chat.open");
  expect(rows.map((e) => [e.kind, e.meta?.status, e.meta?.inputDelayMs])).toEqual([["chat.open", undefined, undefined]]);
});

it("chat.open start keeps every way a chat opens: inbox press/click, Focus, closed tab, deep link", async () => {
  const p = await boot();
  await signIn(p);
  const starts = ["press", "click", "focus", "tab", "link", "bogus"];
  for (const start of starts) p.perfLog(p.perfOpId("chat.open"), "chat.open", "start", { accountId: "301", start });
  await run(10_000);
  const sent = p.sent().filter((s) => s.ok).flatMap((s) => s.body.events).filter((e) => e.kind === "chat.open");
  expect(sent.map((e) => e.meta?.start)).toEqual(["press", "click", "focus", "tab", "link", undefined]);
});
