import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { memoryStore, type OutboxStore } from "./perfOutbox";

const T0 = 1_767_225_600_000;

describe("NLW perf-outbox count guards", () => {
  let visibility: DocumentVisibilityState;

  beforeEach(() => {
    vi.useFakeTimers({ now: T0 });
    visibility = "visible";
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
    sessionStorage.clear();
    localStorage.clear();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.doUnmock("./perfOutbox");
    Reflect.deleteProperty(document, "visibilityState");
  });

  it("healthy shift, tab hide/show, and 65s idle do 0 IDB writes, 0 locks, and 0 repeated sync storage reads", async () => {
    const base = memoryStore();
    const applySpy = vi.fn(base.apply);
    const getSpy = vi.fn(base.get);
    const listSpy = vi.fn(base.list);
    const store: OutboxStore = { list: listSpy, get: getSpy, apply: applySpy };
    const lockSpy = vi.fn(async (name: string, a: unknown, b?: unknown) => {
      const cb = (typeof a === "function" ? a : b) as (lock: Lock | null) => unknown;
      return cb({ name, mode: "exclusive" } as Lock);
    });
    vi.stubGlobal("navigator", { ...navigator, locks: { request: lockSpy, query: async () => ({ held: [], pending: [] }) } });
    const fetchSpy = vi.fn(async (_u: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as { events?: unknown[] };
      const n = Array.isArray(body.events) ? body.events.length : 0;
      return {
        status: 200,
        headers: new Headers(),
        json: async () => ({ ok: true, v: 2, accepted: n, dup: 0, rejected: 0, unscoped: 0, capture: true }),
      };
    });
    vi.stubGlobal("fetch", fetchSpy);

    vi.resetModules();
    vi.doMock("./perfOutbox", async (orig) => ({ ...(await orig<typeof import("./perfOutbox")>()), idbStore: () => store }));
    await import("./perfV2Runtime");
    const perf = await import("./perfLog");
    const { setPerfIdentity } = await import("./perfIdentity");

    const lsGet = vi.spyOn(Storage.prototype, "getItem");
    const lsSet = vi.spyOn(Storage.prototype, "setItem");

    setPerfIdentity("chatter", "7");
    await vi.advanceTimersByTimeAsync(20_000);
    lsGet.mockClear();
    lsSet.mockClear();
    applySpy.mockClear();
    getSpy.mockClear();
    listSpy.mockClear();
    lockSpy.mockClear();

    for (let i = 0; i < 25; i++) perf.perfLog(perf.perfOpId("chat.list"), "chat.list", "requested");
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(2_000);
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(65_000);

    const consoleReads = lsGet.mock.calls.filter(([k]) => k === "chatterly:perf-console").length;
    const earlyReads = lsGet.mock.calls.filter(([k]) => k === "chatterly:perf-early-v2").length;
    const offReads = lsGet.mock.calls.filter(([k]) => String(k).startsWith("perf-outbox-off:")).length;
    expect(applySpy).toHaveBeenCalledTimes(0);
    expect(getSpy).toHaveBeenCalledTimes(0);
    expect(listSpy).toHaveBeenCalledTimes(0);
    expect(lockSpy).toHaveBeenCalledTimes(0);
    expect(consoleReads).toBe(0);
    expect(earlyReads).toBe(0);
    expect(offReads).toBe(0);
    expect(lsSet).toHaveBeenCalledTimes(0);

    fetchSpy.mockClear();
    window.dispatchEvent(new Event("pagehide"));
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(100);
    const nonKeepaliveAfterHide = fetchSpy.mock.calls.filter(([, init]) => !init?.keepalive);
    expect(nonKeepaliveAfterHide).toHaveLength(0);
  });
});
