import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { chatListAccountKey } from "@/hooks/useChatList";
import { QueryClient } from "@tanstack/react-query";
import { relay, RelayError, STALE_CELL_GEN_EVENT } from "./relay";
import { askCells, CELL_FANOUT_TIMEOUT_MS, creatorAndControl, currentCellMap, eachCell, forgetCellMap, loadCellMap, perRelay, refreshCellMap, setStreamGrey, useInboxCellStatus } from "./cellMap";
import { fetchAccounts, ownerAccountsQuery, type AccountsResp } from "./ownerAccounts";
import type { CellMap } from "./cellInbox";
import { routeOf } from "./cellRoute";
import { mergeAudit } from "./relayParts";
import { setCellQuietMsForTests } from "@/lib/cellMap";

beforeEach(() => setCellQuietMsForTests(0));

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 4, placement_gen: 2, cells: ["s02", "s03"],
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "onlyfans", account_id: "20", cell: "s03" }],
};
const ALL = { kind: "all" } as Parameters<typeof chatListAccountKey>[0];

afterEach(() => { forgetCellMap(); vi.restoreAllMocks(); });

describe("chat list key", () => {
  it("env unset (no Cell map): the key is main's", () => {
    expect(chatListAccountKey(ALL, [{ id: "20" }, { id: "10" }])).toBe("10,20");
  });

  it("with a Cell map: actor, grant and Placement generations ride the key; forgetting drops them", async () => {
    vi.spyOn(relay, "get").mockResolvedValue(MAP);
    await loadCellMap();
    expect(chatListAccountKey(ALL, [{ id: "10" }])).toBe("10,@user:u1:4:2");
    forgetCellMap();
    expect(currentCellMap()).toBeNull();
    expect(chatListAccountKey(ALL, [{ id: "10" }])).toBe("10");
  });
});

describe("grey causes", () => {
  it("a Creator that stays grey while its cause changes publishes the new cause", async () => {
    const get = vi.spyOn(relay, "get").mockResolvedValue(MAP);
    await loadCellMap();
    const { result, unmount } = renderHook(() => useInboxCellStatus(undefined));
    act(() => setStreamGrey(new Set(["10", "20"])));
    expect(result.current.causes.get("10")).toBe("stream_down");
    get.mockRejectedValueOnce(new Error("down"));
    await act(async () => { await refreshCellMap(true).catch(() => {}); });
    expect([...result.current.grey].sort()).toEqual(["10", "20"]);
    expect(result.current.causes.get("10")).toBe("map_failed");
    unmount();
  });

  it("Control's edge 502 on /auth/cells with a map held: no Creator greys, reads keep the map, a background refresh follows", async () => {
    vi.useFakeTimers();
    try {
      const get = vi.spyOn(relay, "get").mockResolvedValue(MAP);
      await loadCellMap();
      const { result, unmount } = renderHook(() => useInboxCellStatus(undefined));
      get.mockRejectedValue(new RelayError(502, "", "HTTP 502"));
      await act(async () => { await refreshCellMap(true).catch(() => {}); });
      expect([...result.current.grey]).toEqual([]);
      get.mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
        if (path === "/auth/cells") throw new RelayError(502, "", "HTTP 502");
        return ctx?.cellId;
      }) as typeof relay.get);
      await expect(eachCell((cell) => relay.get<string>("/x", { cellId: cell }))).resolves.toEqual(["s02", "s03"]);
      expect(currentCellMap()).toBe(MAP);
      get.mockResolvedValue(MAP);
      const before = get.mock.calls.filter(([p]) => p === "/auth/cells").length;
      await act(() => vi.advanceTimersByTimeAsync(10_000));
      expect(get.mock.calls.filter(([p]) => p === "/auth/cells").length).toBeGreaterThan(before);
      expect([...result.current.grey]).toEqual([]);
      unmount();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("askCells", () => {
  it("one Cell timing out marks only its own Creators; the other answers", async () => {
    const got = await askCells(MAP, ["10", "20"], undefined, async ({ cell }) => {
      if (cell === "s02") throw Object.assign(new Error("slow"), { name: "TimeoutError" });
      return { value: cell, partial: [] };
    });
    expect(got.map((r) => [r.cell, r.ok])).toEqual([["s02", false], ["s03", true]]);
  });

  it("only a Creator answered from a restored window is re-read; a deadline/429 retry only loads", async () => {
    vi.useFakeTimers();
    try {
      vi.spyOn(relay, "get").mockResolvedValue(MAP);
      await loadCellMap();
      const { result, unmount } = renderHook(() => useInboxCellStatus(undefined));
      await act(async () => {
        await askCells(MAP, ["10", "20"], undefined, async ({ cell }) => cell === "s02"
          ? { value: cell, partial: [], refreshing: ["10"] }
          : { value: cell, partial: ["20"], retryable: ["20"] });
      });
      expect([[...result.current.loading].sort(), [...result.current.rereading]]).toEqual([["10", "20"], ["10"]]);
      unmount();
    } finally {
      vi.useRealTimers();
    }
  });

  it("an outer abort is rethrown, not counted against a Cell", async () => {
    const ac = new AbortController();
    ac.abort();
    await expect(askCells(MAP, ["10"], ac.signal, async () => { throw new Error("aborted"); })).rejects.toThrow("aborted");
  });
});

describe("cell-mode roster", () => {
  it("a Cell that has not answered within the roster wait keeps its Creators as bare rows", async () => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    resetCellFlagForTests();
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    try {
      vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
        if (path === "/auth/cells") return Promise.resolve(MAP);
        if (ctx?.cellId === "s02") return Promise.resolve({ accounts: [{ id: "10", nickname: "Ten", has_session: true }] });
        return new Promise(() => {});
      }) as typeof relay.get);
      const got = fetchAccounts();
      await vi.advanceTimersByTimeAsync(1_000);
      const r = await got;
      expect(r.accounts).toEqual([
        expect.objectContaining({ id: "10", nickname: "Ten", has_session: true }),
        { id: "20", platform: "onlyfans", is_active: true, proxy_down: true, rosterPending: true },
      ]);
    } finally {
      vi.useRealTimers();
      meta.remove();
      resetCellFlagForTests();
    }
  });

  it("a placed watcher comes back only as a watcher, never also as a bare Creator row", async () => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    resetCellFlagForTests();
    try {
      vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
        if (path === "/auth/cells") return Promise.resolve(MAP);
        if (ctx?.cellId === "s02") return Promise.resolve({ accounts: [{ id: "10", nickname: "Ten" }] });
        return Promise.resolve({ accounts: [], watchers: [{ id: "20", nickname: "Watcher", role: "watcher" }] });
      }) as typeof relay.get);
      const r = await fetchAccounts();
      expect(r.accounts.map((a) => a.id)).toEqual(["10"]);
      expect(r.watchers?.map((w) => w.id)).toEqual(["20"]);
    } finally {
      meta.remove();
      resetCellFlagForTests();
    }
  });
});

it("reloads once and keeps the prior grants when the control Cell fails", async () => {
  vi.useFakeTimers();
  try {
    const get = vi.spyOn(relay, "get").mockResolvedValueOnce(MAP).mockRejectedValueOnce(new Error("offline"));
    await loadCellMap();
    const reload = refreshCellMap();
    expect(refreshCellMap()).toBe(reload);
    const failed = expect(reload).rejects.toThrow("offline");
    await vi.advanceTimersByTimeAsync(2_500);
    await failed;
    expect(currentCellMap()).toBe(MAP);
    const revoked = { ...MAP, grant_gen: 5, accounts: [] };
    get.mockResolvedValueOnce(revoked);
    const next = refreshCellMap();
    await vi.advanceTimersByTimeAsync(2_500);
    await expect(next).resolves.toBe(revoked);
    expect(currentCellMap()).toBe(revoked);
  } finally {
    vi.useRealTimers();
  }
});

it("dedupes refresh events from relay failures", async () => {
  const get = vi.spyOn(relay, "get").mockResolvedValue(MAP);
  const moved = { ...MAP, placement_gen: 3 };
  await loadCellMap();
  const pending = Promise.withResolvers<CellMap>();
  get.mockReturnValueOnce(pending.promise);
  for (const reason of ["stale", "not_owner", "actor_stale"]) {
    window.dispatchEvent(new CustomEvent(STALE_CELL_GEN_EVENT, { detail: { reason } }));
  }
  expect(get).toHaveBeenCalledTimes(2);
  pending.resolve(moved);
  await expect(refreshCellMap()).resolves.toBe(moved);
  expect(currentCellMap()).toBe(moved);
});

it("keeps the cached roster after the paint deadline, then publishes the late answer", async () => {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.appendChild(meta);
  resetCellFlagForTests();
  const client = new QueryClient();
  const options = ownerAccountsQuery("u1");
  const late = Promise.withResolvers<unknown>();
  vi.useFakeTimers({ toFake: ["setTimeout"] });
  try {
    vi.spyOn(relay, "get").mockImplementation(async (path, ctx) => {
      if (path === "/auth/cells") return MAP as never;
      if (ctx?.cellId === "s02") return { accounts: [{ id: "10", nickname: "Ten" }] } as never;
      return late.promise as Promise<never>;
    });
    const first = client.fetchQuery(options);
    await vi.advanceTimersByTimeAsync(1_000);
    expect((await first).accounts.map((a) => a.nickname)).toEqual(["Ten", undefined]);
    late.resolve({ accounts: [{ id: "20", nickname: "Twenty" }] });
    await vi.advanceTimersByTimeAsync(0);
    expect(client.getQueryData<AccountsResp>(options.queryKey)?.accounts.map((a) => a.nickname))
      .toEqual(["Ten", "Twenty"]);
    vi.mocked(relay.get).mockRejectedValue(new Error("offline"));
    const next = await client.fetchQuery({ ...options, staleTime: 0 });
    expect(next.accounts.map((a) => a.nickname)).toEqual(["Ten", "Twenty"]);
  } finally {
    client.clear();
    vi.useRealTimers();
    meta.remove();
    resetCellFlagForTests();
  }
});

it("backs off sequential routing failures and lets stale generation bypass once", async () => {
  vi.useFakeTimers();
  try {
    const get = vi.spyOn(relay, "get").mockResolvedValue(MAP);
    const signal = (reason: string) => window.dispatchEvent(new CustomEvent(STALE_CELL_GEN_EVENT, { detail: { reason } }));
    await loadCellMap();
    signal("stale");
    await refreshCellMap();
    expect(get).toHaveBeenCalledTimes(2);
    signal("stale");
    signal("not_owner");
    signal("not_owner");
    expect(get).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(get).toHaveBeenCalledTimes(3);
  } finally {
    vi.useRealTimers();
  }
});

it("aborts a stalled map read and permits a later refresh", async () => {
  vi.useFakeTimers();
  try {
    const get = vi.spyOn(relay, "get").mockImplementationOnce((_path, _ctx, signal) => new Promise((_resolve, reject) => {
      if (!signal) return reject(new Error("missing deadline"));
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    })).mockResolvedValue(MAP);
    const stalled = expect(loadCellMap()).rejects.toMatchObject({ name: "TimeoutError" });
    await vi.advanceTimersByTimeAsync(4_000);
    await stalled;
    const next = refreshCellMap();
    await vi.advanceTimersByTimeAsync(2_500);
    await expect(next).resolves.toBe(MAP);
    expect(get).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});

describe("a refused Cell stream with the real Cell map", () => {
  const CELLS: CellMap = { ...MAP, control: "c0" };
  let refusing: Set<string>;
  let livez: "ready" | "down" | "stall";
  let renewStatus: number;
  let sources: { url: string; at: number; readyState: number }[];
  let posts: number[];
  let meta: HTMLMetaElement;
  let mods: {
    eventBus: typeof import("./events").eventBus; cellMap: typeof import("./cellMap"); relay: typeof import("./relay").relay;
    RelayError: typeof RelayError; RENEW_GAP_MS: number;
  };

  class FakeEventSource {
    readyState = 0;
    at = Date.now();
    onopen: (() => void) | null = null;
    onmessage: (() => void) | null = null;
    onerror: (() => void) | null = null;
    constructor(public url: string) {
      sources.push(this);
      setTimeout(() => {
        if (this.readyState === 2) return;
        if ([...refusing].some((c) => url.includes(`cell=${c}`))) { this.readyState = 2; this.onerror?.(); return; }
        this.readyState = 1;
        this.onopen?.();
      }, 0);
    }
    addEventListener() {}
    close() { this.readyState = 2; }
  }

  const aborted = (signal?: AbortSignal | null) => new Promise<never>((_, reject) => {
    signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
  });
  const fetched = (path: string) => vi.mocked(fetch).mock.calls.filter(([u]) => String(u).startsWith(path)).length;
  const of = (cell: string) => sources.filter((s) => s.url.includes(`cell=${cell}`));
  const opens = (cell: string) => of(cell).map((s) => sources.indexOf(s));
  const step = async (ms: number) => { for (let t = 0; t < ms; t += 250) await act(() => vi.advanceTimersByTimeAsync(250)); };

  beforeEach(async () => {
    vi.useFakeTimers();
    vi.resetModules();
    vi.spyOn(Math, "random").mockReturnValue(0);
    refusing = new Set();
    livez = "ready";
    renewStatus = 200;
    sources = [];
    posts = [];
    meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.append(meta);
    vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
      const c = new AbortController();
      setTimeout(() => c.abort(new DOMException("timed out", "TimeoutError")), ms);
      return c.signal;
    });
    vi.stubGlobal("EventSource", FakeEventSource);
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/auth/actor") { posts.push(Date.now()); return new Response(null, { status: renewStatus }); }
      if (url.startsWith("/livez")) {
        if (livez === "stall") return aborted(init?.signal);
        const cell = new URL(url, "http://x").searchParams.get("cell");
        return livez === "ready" ? Response.json({ cell, ready: true }) : new Response(null, { status: 502 });
      }
      return new Response(null, { status: 404 });
    }));
    const relayMod = await import("./relay");
    mods = {
      eventBus: (await import("./events")).eventBus, cellMap: await import("./cellMap"), relay: relayMod.relay,
      RelayError: relayMod.RelayError, RENEW_GAP_MS: (await import("./eventBusReducer")).RENEW_GAP_MS,
    };
    mods.cellMap.setCellQuietMsForTests(0);
  });

  afterEach(async () => {
    mods.eventBus.unwatch();
    mods.cellMap.forgetCellMap();
    (await import("./actorRenew")).resetActorRenewal();
    meta.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  async function liveBus() {
    vi.spyOn(mods.relay, "get").mockResolvedValue(CELLS);
    await mods.cellMap.loadCellMap();
    mods.eventBus.on("toasts", () => {});
    mods.eventBus.setScope("all");
    await vi.advanceTimersByTimeAsync(100);
    expect(opens("s02")).toHaveLength(1);
    vi.mocked(fetch).mockClear();
  }

  function watch() {
    const ups = vi.fn();
    const off = mods.cellMap.onCellsUp(ups);
    let everDown = false;
    const down = renderHook(() => {
      const d = mods.cellMap.useDownCells();
      if (d.length) everDown = true;
      return d;
    });
    return { ups, down, everDown: () => everDown, stop: () => { off(); down.unmount(); } };
  }

  function refuse(): number {
    refusing.add("s02");
    const last = of("s02").at(-1)! as unknown as FakeEventSource;
    last.readyState = 2;
    last.onerror?.();
    return Date.now();
  }

  const sinceRefusal = (t0: number) => of("s02").slice(1).map((s) => Math.round((s.at - t0) / 1_000) * 1_000);
  const gaps = (xs: number[]) => xs.slice(1).map((x, i) => x - xs[i]);

  it("healthy Cell refusing the stream: no Cell down, no up burst, the renew reopen then only the backoff", async () => {
    await liveBus();
    const w = watch();
    const t0 = refuse();
    await step(60_000);
    expect(w.everDown()).toBe(false);
    expect(w.ups).not.toHaveBeenCalled();
    expect(opens("s02")).toHaveLength(4);
    expect(sinceRefusal(t0)).toEqual([0, 10_000, 30_000]);
    expect(posts).toHaveLength(1);
    w.stop();
  });

  it("Control down too: asked again RENEW_GAP_MS after the failure, never two inside it, no up burst to invalidate queries", async () => {
    renewStatus = 503;
    await liveBus();
    const w = watch();
    const t0 = refuse();
    await step(60_000);
    expect(gaps(posts).map((g) => Math.round(g / 1_000) * 1_000)).toEqual([mods.RENEW_GAP_MS]);
    expect(w.ups).not.toHaveBeenCalled();
    expect(w.everDown()).toBe(false);
    const [first, jittered, due] = sinceRefusal(t0);
    expect([first, due]).toEqual([5_000, 30_000]);
    expect(jittered).toBeGreaterThanOrEqual(15_000);
    expect(jittered).toBeLessThanOrEqual(20_000);
    w.stop();
  });

  it("a Cell that stops answering /livez shows Cell down and recovers with one catch-up", async () => {
    await liveBus();
    livez = "down";
    const w = watch();
    refuse();
    await step(3_000);
    expect(w.down.result.current.map((d) => d.cell)).toEqual(["s02"]);
    const before = opens("s02").length;
    livez = "ready";
    refusing.clear();
    await step(12_000);
    expect(w.down.result.current).toEqual([]);
    expect(w.ups).toHaveBeenCalledTimes(1);
    expect(opens("s02").length).toBeGreaterThan(before);
    w.stop();
  });

  it("a /livez that stalls until its 4 s abort: one check, then Cell down", async () => {
    await liveBus();
    livez = "stall";
    const w = watch();
    refuse();
    await step(3_750);
    refuse();
    await step(0);
    expect(fetched("/livez")).toBe(1);
    expect(w.down.result.current).toEqual([]);
    await step(500);
    expect(w.down.result.current.map((d) => d.cell)).toEqual(["s02"]);
    w.stop();
  });

  it("online while the Cell map is still loading retries the map at once and opens the streams", async () => {
    const get = vi.spyOn(mods.relay, "get").mockRejectedValue(new mods.RelayError(502, "", "HTTP 502"));
    mods.eventBus.on("toasts", () => {});
    mods.eventBus.setScope("all");
    await vi.advanceTimersByTimeAsync(1_500);
    expect(sources).toHaveLength(0);
    get.mockResolvedValue(CELLS);
    window.dispatchEvent(new Event("online"));
    await vi.advanceTimersByTimeAsync(200);
    expect(opens("s02")).toHaveLength(1);
  });

  it("online during a hanging map load: when that load fails the retry starts at once", async () => {
    const get = vi.spyOn(mods.relay, "get").mockImplementation(((_p: string, _c: unknown, signal?: AbortSignal) => aborted(signal)) as typeof mods.relay.get);
    mods.eventBus.on("toasts", () => {});
    mods.eventBus.setScope("all");
    await vi.advanceTimersByTimeAsync(1_000);
    window.dispatchEvent(new Event("online"));
    get.mockResolvedValue(CELLS);
    await vi.advanceTimersByTimeAsync(2_600);
    expect(get).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(100);
    expect(opens("s02")).toHaveLength(1);
  });

  it("a stale map load refused after a scope switch leaves the newer load to decide the phase", async () => {
    const loads: PromiseWithResolvers<CellMap>[] = [];
    const get = vi.spyOn(mods.relay, "get").mockImplementation((() => {
      const l = Promise.withResolvers<CellMap>();
      loads.push(l);
      return l.promise;
    }) as typeof mods.relay.get);
    mods.eventBus.on("toasts", () => {});
    mods.eventBus.setScope("all");
    await vi.advanceTimersByTimeAsync(100);
    expect(loads).toHaveLength(1);
    mods.cellMap.forgetCellMap();
    mods.eventBus.setScope("badges");
    await vi.advanceTimersByTimeAsync(100);
    expect(loads).toHaveLength(2);
    loads[0].reject(new mods.RelayError(401, "", "HTTP 401"));
    await vi.advanceTimersByTimeAsync(0);
    loads[1].reject(new mods.RelayError(502, "", "HTTP 502"));
    get.mockResolvedValue(CELLS);
    await vi.advanceTimersByTimeAsync(5_100);
    expect(sources.length).toBeGreaterThan(0);
  });

  it("three tab-visible wakes in 2 s while the map load waits: one map load", async () => {
    const get = vi.spyOn(mods.relay, "get").mockRejectedValue(new mods.RelayError(502, "", "HTTP 502"));
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
    mods.eventBus.on("toasts", () => {});
    mods.eventBus.setScope("all");
    await vi.advanceTimersByTimeAsync(1_500);
    expect(get).toHaveBeenCalledTimes(1);
    for (let i = 0; i < 3; i++) {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(900);
    }
    expect(get).toHaveBeenCalledTimes(2);
  });
});

describe("single-Creator audit", () => {
  it("reads her Cell and Control once each through the front door: no doubled rows, Control rows included", async () => {
    vi.spyOn(relay, "get").mockResolvedValue({ ...MAP, control: "s01" });
    const rows: Record<string, { id: number; at: string; action: string }[]> = {
      s02: [{ id: 1, at: "2026-12-15T10:00:00Z", action: "POST /api/of/v2/chats/1/messages" }],
      s01: [{ id: 1, at: "2026-12-15T09:00:00Z", action: "clock.in" }],
    };
    const url = "/admin/audit?account_id=10&offset=0&limit=50";
    const parts = await creatorAndControl("10", async (cellId) => {
      const route = routeOf(url, new Headers(cellId ? { "X-Cell-Id": cellId } : {}));
      const at = route === "cell" ? cellId! : "s02";
      return { actions: rows[at], limit: 50, offset: 0 };
    });
    const got = mergeAudit(parts, 0, 50).value.actions.map((a) => [a.cell, a.action]);
    expect(got).toEqual([["s02", "POST /api/of/v2/chats/1/messages"], ["s01", "clock.in"]]);
  });

  it("perRelay bounds a hanging Cell at CELL_FANOUT_TIMEOUT_MS so settings/audit tabs do not hang", async () => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    resetCellFlagForTests();
    vi.useFakeTimers();
    try {
      vi.spyOn(relay, "get").mockResolvedValue({ ...MAP, control: "s01" });
      const pending = perRelay((cellId) => (cellId === "s03" ? new Promise<string>(() => {}) : Promise.resolve(`ok:${cellId}`)));
      await vi.advanceTimersByTimeAsync(CELL_FANOUT_TIMEOUT_MS + 100);
      const parts = await pending;
      expect(parts.filter((p) => p.ok).map((p) => p.cell).sort()).toEqual(["s01", "s02"]);
      expect(parts.filter((p) => !p.ok).map((p) => p.cell)).toEqual(["s03"]);
    } finally {
      vi.useRealTimers();
      meta.remove();
      resetCellFlagForTests();
    }
  });

  it("perRelay with timeoutMs: null does not abort slow writes/exports past CELL_FANOUT_TIMEOUT_MS", async () => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    resetCellFlagForTests();
    vi.useFakeTimers();
    try {
      vi.spyOn(relay, "get").mockResolvedValue({ ...MAP, control: "s01" });
      let finish!: (v: string) => void;
      const slow = new Promise<string>((r) => { finish = r; });
      const signals: (AbortSignal | undefined)[] = [];
      const pending = perRelay((cellId, signal) => {
        signals.push(signal);
        return cellId === "s03" ? slow : Promise.resolve(`ok:${cellId}`);
      }, { timeoutMs: null });
      await vi.advanceTimersByTimeAsync(CELL_FANOUT_TIMEOUT_MS + 5_000);
      finish("ok:s03");
      const parts = await pending;
      expect(parts.every((p) => p.ok)).toBe(true);
      expect(signals.every((s) => s === undefined)).toBe(true);
    } finally {
      vi.useRealTimers();
      meta.remove();
      resetCellFlagForTests();
    }
  });

  it("perRelay forwards outer signal abort and rejects with AbortError", async () => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    resetCellFlagForTests();
    try {
      vi.spyOn(relay, "get").mockResolvedValue({ ...MAP, control: "s01" });
      const ac = new AbortController();
      const received: (AbortSignal | undefined)[] = [];
      const pending = perRelay((_cellId, signal) => {
        received.push(signal);
        return new Promise<string>(() => {});
      }, { signal: ac.signal });
      await Promise.resolve();
      await Promise.resolve();
      ac.abort(new DOMException("cancelled", "AbortError"));
      await expect(pending).rejects.toMatchObject({ name: "AbortError" });
      expect(received.length).toBeGreaterThan(0);
      expect(received.every((s) => s?.aborted)).toBe(true);
    } finally {
      meta.remove();
      resetCellFlagForTests();
    }
  });
});
