import { afterEach, expect, it, vi } from "vitest";

const MAP = { actor: "u", grant_gen: 1, placement_gen: 1, cells: ["s02"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }] };

type Sent = {
  url: string;
  keepalive: boolean;
  bytes: number;
  ok: boolean;
  actor: unknown;
  events: { opId: string; kind: string; meta?: Record<string, unknown> }[];
};

const RELAY_OP_ID = /^[a-z][a-z0-9_.]{0,63}:\d{1,12}:[a-z0-9]{0,8}$/;

const legacySeqs = (n: number) => Array.from({ length: n }, (_, i) => i + 2);

function cells(on: boolean) {
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  if (on) document.head.append(Object.assign(document.createElement("meta"), { name: "oi-cells" }));
}

async function boot(opts: { cells?: boolean } = {}) {
  cells(Boolean(opts.cells));
  vi.resetModules();
  const answers: (number | "reject" | "hold")[] = [];
  const outcomes: boolean[] = [];
  const held: ((status: number) => void)[] = [];
  const fetch = vi.fn((_u: string, _i: RequestInit) => {
    const a = answers.shift() ?? 200;
    const i = outcomes.push(a === 200) - 1;
    if (a === "reject") return Promise.reject(new TypeError("Failed to fetch"));
    if (a === "hold") {
      return new Promise<Response>((res) => held.push((status) => {
        outcomes[i] = status === 200;
        res(new Response("{}", { status }));
      }));
    }
    return Promise.resolve(new Response("{}", { status: a }));
  });
  vi.stubGlobal("fetch", fetch);
  const perf = await import("./perfLog");
  const cellMap = await import("./cellMap");
  const { relay } = await import("./relay");
  const { setPerfIdentity } = await import("./perfIdentity");
  const docId = perf.perfSnapshot()[0].meta?.docId as string;
  const sent = (): Sent[] => fetch.mock.calls
    .map((c, i) => ({
      url: String(c[0]),
      keepalive: c[1].keepalive === true,
      bytes: new TextEncoder().encode(String(c[1].body)).length,
      ok: outcomes[i],
      actor: JSON.parse(String(c[1].body)).actor,
      events: JSON.parse(String(c[1].body)).events as Sent["events"],
    }))
    .filter((s) => s.events.some((e) => e.meta?.docId === docId));
  const op = (): string => perf.perfOpId("chat.list");
  return { ...perf, ...cellMap, relay, setPerfIdentity, docId, sent, fetch, answers, held, op };
}

const tick = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  vi.useRealTimers();
  cells(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(document, "visibilityState");
});

it("Cell map unknown at flush: batch kept, then sent once when the map loads", async () => {
  const p = await boot({ cells: true });
  vi.spyOn(p.relay, "get").mockRejectedValueOnce(new Error("Failed to fetch"));
  await expect(p.loadCellMap()).rejects.toThrow();
  for (let i = 0; i < 60; i++) p.perfLog(p.op(), "chat.list", "requested");
  await tick();
  window.dispatchEvent(new Event("pagehide"));
  expect(p.sent()).toEqual([]);
  vi.spyOn(p.relay, "get").mockResolvedValue(MAP);
  p.forgetCellMap();
  await p.loadCellMap();
  await tick();
  const sent = p.sent();
  expect(sent.map((s) => [s.url, s.keepalive])).toEqual([["/admin/perflog/ingest?cell=s01", false]]);
  const seqs = sent[0].events.map((e) => e.meta?.seq);
  expect(seqs).toEqual(legacySeqs(60));
  window.dispatchEvent(new Event("pagehide"));
  expect(p.sent()).toHaveLength(1);
});

it("seq strictly increasing per document across flushes and the unload beacon", async () => {
  const p = await boot();
  for (let i = 0; i < 50; i++) p.perfLog(p.op(), "chat.list", "requested");
  await tick();
  p.perfLog(p.perfOpId("chat.messages"), "chat.messages", "requested", { seq: 999, docId: "0f8e2a4c-1b3d-4e5f-8a9b-0c1d2e3f4a5b" });
  p.perfLog(p.perfOpId("unregistered.kind"), "unregistered.kind", "requested", { seq: 5 });
  p.perfLog(p.perfOpId("chat.list"), "chat.list", "painted");
  window.dispatchEvent(new Event("pagehide"));
  const sent = p.sent();
  expect(sent).toHaveLength(2);
  const mine = sent.flatMap((s) => s.events);
  expect(mine.filter((e) => e.kind === "unregistered.kind")).toEqual([]);
  expect(p.perfSnapshot().filter((e) => e.kind === "unregistered.kind")).toEqual([]);
  expect(mine.every((e) => e.meta?.docId === p.docId)).toBe(true);
  expect(mine.map((e) => e.meta?.seq)).toEqual(legacySeqs(52));
  const ops = mine.filter((e) => e.kind !== "tab").map((e) => e.opId);
  expect(ops).toHaveLength(52);
  expect(ops.filter((id) => !RELAY_OP_ID.test(id))).toEqual([]);
});

function seqs(sent: Sent[]): unknown[] {
  return sent.filter((s) => s.ok).flatMap((s) => s.events).map((e) => e.meta?.seq)
    .sort((a, b) => Number(a) - Number(b));
}

async function backlog(p: Awaited<ReturnType<typeof boot>>, n: number) {
  vi.stubGlobal("fetch", undefined);
  for (let i = 0; i < n; i++) p.perfLog(p.op(), "chat.list", "requested");
  await tick();
  vi.stubGlobal("fetch", p.fetch);
}

it("unload with a >500-event backlog: keepalive chunks stay under the 64 KiB in-flight budget, rest goes later", async () => {
  const p = await boot();
  await backlog(p, 1200);
  window.dispatchEvent(new Event("pagehide"));
  const unload = p.sent();
  expect(unload.length).toBeGreaterThan(0);
  expect(unload.every((s) => s.keepalive && s.bytes <= 60_000)).toBe(true);
  expect(unload.reduce((n, s) => n + s.bytes, 0)).toBeLessThanOrEqual(65_536);
  expect(unload.flatMap((s) => s.events).length).toBeLessThan(1201);
  await tick();
  for (let i = 0; i < 50; i++) p.perfLog(p.op(), "chat.list", "requested");
  await tick();
  const later = p.sent().slice(unload.length);
  expect(later.length).toBeGreaterThan(0);
  expect(later.every((s) => s.events.length <= 500 && (!s.keepalive || s.bytes <= 60_000))).toBe(true);
  expect(seqs(p.sent())).toEqual(legacySeqs(1250));
});

it("URL back with a >500-event backlog: POSTs of at most 500 events, no keepalive, nothing lost", async () => {
  const p = await boot({ cells: true });
  vi.spyOn(p.relay, "get").mockRejectedValueOnce(new Error("Failed to fetch"));
  await expect(p.loadCellMap()).rejects.toThrow();
  for (let i = 0; i < 1200; i++) p.perfLog(p.op(), "chat.list", "requested");
  await tick();
  expect(p.sent()).toEqual([]);
  vi.spyOn(p.relay, "get").mockResolvedValue(MAP);
  p.forgetCellMap();
  await p.loadCellMap();
  await tick();
  const sent = p.sent();
  expect(sent.map((s) => s.events.length)).toEqual([500, 500, 200]);
  expect(sent.every((s) => !s.keepalive)).toBe(true);
  expect(seqs(sent)).toEqual(legacySeqs(1200));
});

it("503 answer: events re-queued, no retry storm, sent once on the next flush", async () => {
  const p = await boot();
  p.answers.push(503);
  for (let i = 0; i < 50; i++) p.perfLog(p.op(), "chat.list", "requested");
  await tick();
  expect(p.sent().map((s) => s.ok)).toEqual([false]);
  for (let i = 0; i < 10; i++) p.perfLog(p.op(), "chat.list", "requested");
  await tick();
  expect(p.sent()).toHaveLength(1);
  window.dispatchEvent(new Event("pagehide"));
  await tick();
  expect(p.sent().map((s) => s.ok)).toEqual([false, true]);
  expect(seqs(p.sent())).toEqual(legacySeqs(60));
});

it("reload: same tabId, new docId, seq from 0", async () => {
  const a = await boot();
  a.perfLog(a.op(), "chat.list", "requested");
  const b = await boot();
  expect(b.perfTabContext().tabId).toBe(a.perfTabContext().tabId);
  expect(b.docId).not.toBe(a.docId);
  expect(b.docId).toMatch(/^[0-9a-f-]{36}$/);
  expect(b.perfSnapshot().map((e) => [e.kind, e.meta?.seq])).toEqual([["tab", 0], ["tab.vis", 1]]);
  expect(sessionStorage.getItem("chatterly:perf-doc-id")).toBeNull();
  expect(JSON.stringify({ ...sessionStorage, ...localStorage })).not.toContain(b.docId);
});

it("Event Timing absent: no crash, no interaction.slow", async () => {
  vi.stubGlobal("PerformanceObserver", undefined);
  const p = await boot();
  window.dispatchEvent(new Event("pagehide"));
  expect(p.sent().flatMap((s) => s.events).filter((e) => e.kind === "interaction.slow")).toEqual([]);
});

it("Event Timing present: counts slow interactions only, named by data-track or role", async () => {
  let deliver: (entries: object[]) => void = () => {};
  const observe = vi.fn();
  class FakeObserver {
    static supportedEntryTypes = ["event"];
    constructor(cb: (list: { getEntries: () => object[] }) => void) {
      deliver = (entries) => cb({ getEntries: () => entries });
    }
    observe = observe;
  }
  vi.stubGlobal("PerformanceObserver", FakeObserver);
  const p = await boot();
  expect(observe).toHaveBeenCalledWith(expect.objectContaining({ type: "event" }));
  document.body.innerHTML = '<button id="b">secret text</button><div data-track="tab"><span id="s">x</span></div>';
  const b = document.getElementById("b");
  const s = document.getElementById("s");
  deliver([
    { duration: 240, interactionId: 1, target: b },
    { duration: 260, interactionId: 1, target: b },
    { duration: 120, interactionId: 2, target: b },
    { duration: 300, interactionId: 3, target: s },
    { duration: 500, interactionId: 0, target: b },
  ]);
  window.dispatchEvent(new Event("pagehide"));
  const slow = p.sent().flatMap((s) => s.events).filter((e) => e.kind === "interaction.slow");
  expect(slow.map((e) => ({ name: e.meta?.name, count: e.meta?.count }))).toEqual([
    { name: "button", count: 1 },
    { name: "tab", count: 1 },
  ]);
  expect(JSON.stringify(p.sent())).not.toContain("secret");
});

it("slow interaction names its data-track button, never label text", async () => {
  let deliver: (entries: object[]) => void = () => {};
  class FakeObserver {
    static supportedEntryTypes = ["event"];
    constructor(cb: (list: { getEntries: () => object[] }) => void) {
      deliver = (entries) => cb({ getEntries: () => entries });
    }
    observe() {}
  }
  vi.stubGlobal("PerformanceObserver", FakeObserver);
  const p = await boot();
  document.body.innerHTML = '<button data-track="vault"><svg><path id="a"/></svg></button>'
    + '<button data-track="Sentinel_Q7" id="b">x</button><button aria-label="Open chat with Sentinel_Q7" id="c">x</button>';
  const at = (id: string) => document.getElementById(id);
  deliver([
    { duration: 240, interactionId: 1, target: at("a") },
    { duration: 260, interactionId: 2, target: at("a") },
    { duration: 300, interactionId: 3, target: at("b") },
    { duration: 300, interactionId: 4, target: at("c") },
  ]);
  window.dispatchEvent(new Event("pagehide"));
  const slow = p.sent().flatMap((s) => s.events).filter((e) => e.kind === "interaction.slow");
  expect(slow.map((e) => [e.meta?.name, e.meta?.count])).toEqual([["vault", 2], ["button", 2]]);
  expect(JSON.stringify(p.sent())).not.toContain("Sentinel");
});

it("perfFgNow excludes hidden-tab time", async () => {
  let now = 1000;
  vi.spyOn(performance, "now").mockImplementation(() => now);
  let state: DocumentVisibilityState = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  const p = await boot();
  const start = p.perfFgNow();
  now = 1300;
  state = "hidden";
  document.dispatchEvent(new Event("visibilitychange"));
  now = 5000;
  state = "visible";
  document.dispatchEvent(new Event("visibilitychange"));
  now = 5200;
  expect(p.perfFgNow() - start).toBe(500);
});

const FLUSH_TICK = 10_000;

function many(p: Awaited<ReturnType<typeof boot>>, n: number) {
  for (let i = 0; i < n; i++) p.perfLog(p.op(), "chat.list", "requested");
}

it("while failing: one probe chunk at a time, rest queued, the probe's success clears it", async () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  const p = await boot();
  p.answers.push(503);
  many(p, 50);
  await tick();
  many(p, 1200);
  await tick();
  expect(p.sent()).toHaveLength(1);
  p.answers.push("hold");
  vi.advanceTimersByTime(FLUSH_TICK);
  expect(p.sent()).toHaveLength(2);
  expect(p.sent()[1].events).toHaveLength(500);
  vi.advanceTimersByTime(FLUSH_TICK);
  window.dispatchEvent(new Event("pagehide"));
  expect(p.sent()).toHaveLength(2);
  p.held[0](200);
  await tick();
  vi.advanceTimersByTime(FLUSH_TICK);
  await tick();
  expect(p.sent()).toHaveLength(4);
  expect(seqs(p.sent())).toEqual(legacySeqs(1250));
});

it("a success already in flight when a 5xx lands does not clear failing", async () => {
  const p = await boot();
  p.answers.push("hold", 503, 200);
  many(p, 1001);
  await tick();
  expect(p.sent().map((s) => s.events.length)).toEqual([500, 500, 1]);
  p.held[0](200);
  await tick();
  many(p, 50);
  await tick();
  expect(p.sent()).toHaveLength(3);
});

it("no answer (offline, rejected fetch): chunk re-queued, sent once on recovery", async () => {
  const p = await boot();
  p.answers.push("reject");
  many(p, 50);
  await tick();
  expect(p.sent().map((s) => s.ok)).toEqual([false]);
  p.perfLog(p.op(), "chat.list", "painted");
  window.dispatchEvent(new Event("pagehide"));
  await tick();
  window.dispatchEvent(new Event("pagehide"));
  expect(p.sent().map((s) => s.ok)).toEqual([false, true]);
  expect(seqs(p.sent())).toEqual(legacySeqs(51));
});

it("regular flushes never ride keepalive; the unload flush does when the chunk fits", async () => {
  const p = await boot();
  many(p, 260);
  await tick();
  many(p, 10);
  window.dispatchEvent(new Event("pagehide"));
  const [regular, unload] = p.sent();
  expect(regular.keepalive).toBe(false);
  expect(unload.keepalive).toBe(true);
});

function fakeEventTiming() {
  let deliver: (entries: object[]) => void = () => {};
  const pending: object[] = [];
  class FakeObserver {
    static supportedEntryTypes = ["event"];
    constructor(cb: (list: { getEntries: () => object[] }) => void) {
      deliver = (entries) => cb({ getEntries: () => entries });
    }
    observe = vi.fn();
    takeRecords = () => pending.splice(0);
  }
  vi.stubGlobal("PerformanceObserver", FakeObserver);
  return { deliver: (entries: object[]) => deliver(entries), pending };
}

it("slow counts stay with the actor current when they were recorded", async () => {
  const et = fakeEventTiming();
  const p = await boot();
  document.body.innerHTML = '<button id="b">x</button>';
  const b = document.getElementById("b");
  p.setPerfIdentity("chatter", "a");
  et.deliver([{ duration: 300, interactionId: 1, target: b }]);
  p.setPerfIdentity("chatter", "b");
  et.deliver([{ duration: 300, interactionId: 2, target: b }]);
  p.setPerfIdentity("chatter", "c");
  window.dispatchEvent(new Event("pagehide"));
  const slow = p.sent().flatMap((s) => s.events.filter((e) => e.kind === "interaction.slow").map((e) => [s.actor, e.meta?.count]));
  expect(slow).toEqual([["chatter:a", 1], ["chatter:b", 1]]);
});

it.each(["pagehide", "hidden"])("final flush on %s drains Event Timing records not yet delivered", async (how) => {
  const et = fakeEventTiming();
  let state: DocumentVisibilityState = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  const p = await boot();
  document.body.innerHTML = '<button id="b">x</button>';
  et.pending.push({ duration: 300, interactionId: 7, target: document.getElementById("b") });
  if (how === "pagehide") window.dispatchEvent(new Event("pagehide"));
  else {
    state = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
  }
  const slow = p.sent().flatMap((s) => s.events).filter((e) => e.kind === "interaction.slow");
  expect(slow.map((e) => [e.meta?.name, e.meta?.count])).toEqual([["button", 1]]);
});
