import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";

type Handler = (e: Record<string, unknown>, type: string) => void;
const handlers = new Map<string, Set<Handler>>();
const stateListeners = new Set<(c: boolean) => void>();
let paused = false;
const badgesCells = new Set<string>();
vi.mock("@/lib/events", () => ({
  eventBus: {
    isPaused: () => paused,
    badgesOnly: (cell: string) => badgesCells.has(cell),
    on(type: string, fn: Handler) {
      if (!handlers.has(type)) handlers.set(type, new Set());
      handlers.get(type)!.add(fn);
      return () => handlers.get(type)!.delete(fn);
    },
    onStateChange(fn: (c: boolean) => void) {
      stateListeners.add(fn);
      fn(false);
      return () => stateListeners.delete(fn);
    },
    onStreamState(fn: StreamFn) {
      streamListeners.add(fn);
      return () => streamListeners.delete(fn);
    },
  },
}));
type StreamFn = (c: { connected: boolean; accounts: readonly string[] | null }) => void;
const streamListeners = new Set<StreamFn>();
let cells = false;
let extraPlaced: { platform: string; account_id: string; cell: string }[] = [];
let mapLoaded = true;
let control: string | undefined;
const refresh = vi.fn();
vi.mock("@/lib/cellFlag", () => ({ cellMode: () => cells }));
vi.mock("@/lib/cellMap", async (orig) => ({
  ...(await orig<object>()),
  refreshCellMap: () => refresh(),
  currentCellMap: () => (cells && mapLoaded ? {
    control,
    accounts: [{ platform: "onlyfans", account_id: "10", cell: "s01" }, { platform: "onlyfans", account_id: "20", cell: "s02" },
      ...extraPlaced],
  } : null),
}));

let mockUser: { user_id: string; username: string } | null = null;
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<object>()),
  useUser: () => ({ user: mockUser, loading: false }),
  useOptionalUser: () => (mockUser ? { user: mockUser, loading: false } : null),
}));
vi.mock("@/contexts/ChatterContext", async (orig) => ({
  ...(await orig<object>()),
  useChatter: () => ({ chatter: null }),
  useOptionalChatter: () => null,
}));

import { resetInline, seedInline, takeInline } from "@/lib/inlineBoot";
import { makeTestQueryClient } from "@/test-utils";
import { rosterKey } from "@/hooks/useAccountRow";
import { useAccounts } from "@/hooks/useAccounts";
import { relay } from "@/lib/relay";
import { resyncPending } from "@/lib/resyncMark";
import { isArmed, resetReadGate } from "@/lib/ofReadGate";
import { resetRosterCountsModuleState } from "./useRosterCounts";
import { ROSTER_BUMPS_KEY } from "./useRosterBumps";
import { pendingCount, type RosterBumps } from "./rosterBumps";
import {
  COALESCE_MS, DROP_GRACE_MS, MAX_FAN_FLIPS, RESYNC_MIN_MS, SALES_MIN_MS, fanFlipCountForTests, flipCachedReadState,
  useAccountStateEvents, warmMark,
} from "./useAccountStateEvents";

function emit(type: string, e: Record<string, unknown> = {}) {
  act(() => { for (const fn of handlers.get(type) ?? []) fn(e, type); });
}

function mount(qc = makeTestQueryClient()) {
  const spy = vi.spyOn(qc, "invalidateQueries").mockResolvedValue();
  renderHook(() => useAccountStateEvents(), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    ),
  });
  const keys = () => spy.mock.calls.map(([f]) => (f as { queryKey?: unknown } | undefined)?.queryKey ?? "ALL");
  return { spy, keys };
}

describe("useAccountStateEvents", () => {
  beforeEach(() => {
    vi.useFakeTimers(); handlers.clear(); stateListeners.clear(); streamListeners.clear(); paused = false; cells = false; extraPlaced = []; mapLoaded = true; control = undefined;
  });
  afterEach(() => { vi.useRealTimers(); });

  it("invalidates assignments even when the Cell map fails to reload", async () => {
    cells = true;
    refresh.mockRejectedValueOnce(new Error("offline"));
    const { keys } = mount();
    emit("assignment_changed");
    await act(async () => {});
    expect(keys()).toEqual([["accounts"], ["chatter"], ["employees"]]);
  });

  it("refetches everything on resync now, and once more at the window's end for later ones", () => {
    const { keys } = mount();
    emit("resync");
    expect(keys()).toEqual(["ALL"]);
    emit("resync");
    emit("resync");
    expect(keys()).toEqual(["ALL"]);
    act(() => { vi.advanceTimersByTime(RESYNC_MIN_MS - 1); });
    expect(keys()).toEqual(["ALL"]);
    act(() => { vi.advanceTimersByTime(1); });
    expect(keys()).toEqual(["ALL", "ALL"]);
    act(() => { vi.advanceTimersByTime(RESYNC_MIN_MS); });
    emit("resync");
    act(() => { vi.advanceTimersByTime(2 * RESYNC_MIN_MS); });
    expect(keys()).toEqual(["ALL", "ALL", "ALL"]);
  });

  it("gathers back-to-back run and scheduled-send events into one invalidation per key", () => {
    const { keys } = mount();
    const run = { __account_id: "7", rule_run_finished: { kind: "scheduled_send", status: "ok" } };
    emit("scheduled_send_changed", { __account_id: "7", scheduled_send_changed: { job_id: 1 } });
    emit("rule_run_finished", run);
    emit("rule_run_finished", run);
    expect(keys()).toEqual([]);
    act(() => { vi.advanceTimersByTime(COALESCE_MS); });
    expect(keys()).toEqual([
      ["scheduled-sends", "7"], ["automation-rules", "7"], ["stats", "automation-runs"],
    ]);
  });

  it("session_dead refetches the owner's and the chatter's own accounts lists (the Disconnected mark in either scope)", () => {
    const { keys } = mount();
    emit("session_dead", { __account_id: "7", session_dead: { reason: "401" } });
    expect(keys()).toEqual([["accounts"], ["chatter", "self", "accounts"], ["app-errors", "recent"]]);
  });

  it("refetches the Full AI Chatter read when a full_ai_chat run finishes", () => {
    const { keys } = mount();
    emit("rule_run_finished", { __account_id: "7", rule_run_finished: { kind: "full_ai_chat", status: "ok" } });
    act(() => { vi.advanceTimersByTime(COALESCE_MS); });
    expect(keys()).toEqual([["automation-rules", "7"], ["stats", "automation-runs"], ["full-ai-today", "7"]]);
  });

  it("refetches the reports and dashboard on a sale, then once more per window, never the Sales records list", () => {
    const { spy } = mount();
    const sale = (fan: number) => ({ __account_id: "7", transaction_recorded: { fan_id: fan, kind: "tip" } });
    emit("transaction_recorded", sale(1));
    expect(spy).toHaveBeenCalledTimes(1);
    const { predicate } = spy.mock.calls[0][0] as { predicate: (q: unknown) => boolean };
    const hit = (queryKey: unknown[]) => predicate({ queryKey });
    expect(hit(["stats", "fan-report", "2026-03-01"])).toBe(true);
    expect(hit(["dashboard", "kpis"])).toBe(true);
    expect(hit(["competitor"])).toBe(true);
    expect(hit(["stats", "sales-records", "from=2026-03-01"])).toBe(false);
    expect(hit(["fan", "7", 1])).toBe(false);

    emit("transaction_recorded", sale(2));
    emit("transaction_recorded", sale(3));
    act(() => { vi.advanceTimersByTime(SALES_MIN_MS - 1); });
    expect(spy).toHaveBeenCalledTimes(1);
    act(() => { vi.advanceTimersByTime(1); });
    expect(spy).toHaveBeenCalledTimes(2);
  });

  describe("creator_warmed", () => {
    const warmed = (aid: string, extra: Record<string, unknown> = {}) =>
      ({ __account_id: aid, creator_warmed: { account_id: aid, at: "2026-11-09T10:00:00Z", ...extra } });
    const ROSTER = ["roster-counts", "u1"];
    const qcKeep = () => new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false, staleTime: 0 } } });
    const empty = (qc: QueryClient, queryKey: unknown[]) => qc.getQueryCache().build(qc, { queryKey });
    function inFlight(qc: QueryClient, queryKey: unknown[], data: unknown) {
      let end!: () => void;
      void qc.fetchQuery({ queryKey, queryFn: () => new Promise((r) => { end = () => r(data); }) });
      return () => act(async () => { end(); await Promise.resolve(); await Promise.resolve(); });
    }
    beforeEach(() => { resetReadGate(); resetRosterCountsModuleState(); });

    it.each([
      ["a read in flight: re-read (it may predate the warm)", { fetchStatus: "fetching", dataUpdatedAt: 5, errorUpdatedAt: 0 }, true, "must"],
      ["data, the event carries the value: written", { fetchStatus: "idle", dataUpdatedAt: 5, errorUpdatedAt: 0 }, true, "write"],
      ["no data, the event carries the value: written (an unarmed count's first read)", { fetchStatus: "idle", dataUpdatedAt: 0, errorUpdatedAt: 0 }, true, "write"],
      ["data, no value: re-read unless a read ends first", { fetchStatus: "idle", dataUpdatedAt: 5, errorUpdatedAt: 0 }, false, "unless"],
      ["an error, no value: re-read unless a read ends first", { fetchStatus: "idle", dataUpdatedAt: 0, errorUpdatedAt: 5 }, false, "unless"],
      ["never read, no value: nothing (its first read is the warm's)", { fetchStatus: "idle", dataUpdatedAt: 0, errorUpdatedAt: 0 }, false, "skip"],
    ] as const)("warmMark: %s", (_n, s, hasValue, want) => {
      expect(warmMark(s, hasValue)).toBe(want);
    });

    it("writes the notif count it carries, not its roster; re-reads only lists read before it, gathered per window; arms at once", () => {
      const qc = qcKeep();
      const counts = { counts: { 7: { unread: 0, owe_reply: 0 }, 9: { unread: 4, owe_reply: 0 } } };
      qc.setQueryData(ROSTER, counts);
      qc.setQueryData(["of-notif-count", "7"], 1);
      qc.setQueryData(["notif-list", "7", "tip"], { list: [] });
      empty(qc, ["notif-list", "8", "tip"]);
      empty(qc, ["of-notif-count", "8"]);
      const { keys } = mount(qc);
      emit("creator_warmed", warmed("7", { roster: { unread: 2, owe_reply: 1, as_of: 200 }, notif_count: 5, now: Date.now() }));
      emit("creator_warmed", warmed("8", {
        roster: { unread: 1, owe_reply: 0, as_of: 200 }, notif_count: 3, notif_counts: { all: 3, subscribed: 2, tip: 1 }, now: Date.now(),
      }));
      expect([isArmed("7"), isArmed("8"), isArmed("9")]).toEqual([true, true, false]);
      expect(qc.getQueryData(ROSTER)).toBe(counts);
      expect([qc.getQueryData(["of-notif-count", "7"]), qc.getQueryData(["of-notif-count", "8"])])
        .toEqual([{ all: 5 }, { all: 3, subscribed: 2, tip: 1 }]);
      expect(keys()).toEqual([]);
      act(() => { vi.advanceTimersByTime(COALESCE_MS); });
      expect(keys()).toEqual([["notif-list", "7", "tip"]]);
    });

    it("without values (an old relay, an expired entry): re-reads what it holds, not what it never read; never roster-counts", () => {
      const qc = qcKeep();
      qc.setQueryData(ROSTER, { counts: {} });
      qc.setQueryData(["of-notif-count", "7"], 1);
      empty(qc, ["notif-list", "7", "tip"]);
      const { keys } = mount(qc);
      emit("creator_warmed", warmed("7"));
      emit("creator_warmed", warmed("7"));
      act(() => { vi.advanceTimersByTime(COALESCE_MS); });
      expect(keys()).toEqual([["of-notif-count", "7"]]);
    });

    it("a list read ending after it is not re-read; one in flight when it came is, even after that read ends", async () => {
      const qc = qcKeep();
      qc.setQueryData(["notif-list", "7", "tip"], { list: [] });
      const endPurchases = inFlight(qc, ["notif-list", "7", "purchases"], { list: [] });
      const { keys } = mount(qc);
      emit("creator_warmed", warmed("7"));
      await act(async () => { await qc.fetchQuery({ queryKey: ["notif-list", "7", "tip"], queryFn: async () => ({ list: [1] }) }); });
      await endPurchases();
      act(() => { vi.advanceTimersByTime(COALESCE_MS); });
      expect(keys()).toEqual([["notif-list", "7", "purchases"]]);
    });

    it("a roster read in flight when it came: untouched, no re-read; the read's answer stands", async () => {
      const qc = qcKeep();
      qc.setQueryData(ROSTER, { counts: { 7: { unread: 0, owe_reply: 0 } } });
      const end = inFlight(qc, ROSTER, { counts: { 7: { unread: 5, owe_reply: 0 } } });
      const { keys } = mount(qc);
      emit("creator_warmed", warmed("7", { roster: { unread: 2, owe_reply: 1, as_of: 200 }, now: Date.now() }));
      expect((qc.getQueryData(ROSTER) as { counts: Record<string, unknown> }).counts[7]).toEqual({ unread: 0, owe_reply: 0 });
      await end();
      expect((qc.getQueryData(ROSTER) as { counts: Record<string, unknown> }).counts[7]).toEqual({ unread: 5, owe_reply: 0 });
      act(() => { vi.advanceTimersByTime(COALESCE_MS); });
      expect(keys()).toEqual([]);
    });

    it("ignores a warm with no Creator", () => {
      const { keys } = mount();
      emit("creator_warmed", { creator_warmed: {} });
      act(() => { vi.advanceTimersByTime(COALESCE_MS); });
      expect(keys()).toEqual([]);
    });
  });

  describe("creator_refreshed", () => {
    const STORE = ["creator-freshness", "anon"];
    const snap = (seq: number, at: number) => ({
      account_id: "7", boot: 1000, seq, now: 5_000, at, cycle_s: 600, live: "up", live_since: null, values: {},
    });
    const refreshed = (seq: number, at: number) => ({ __account_id: "7", creator_refreshed: snap(seq, at) });
    beforeEach(() => { resetReadGate(); });

    it("dispatches `refreshed` into the store; arms no read, invalidates no money list", () => {
      const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false, staleTime: 0 } } });
      qc.setQueryData(["notif-list", "7", "tip"], { list: [] });
      const { keys } = mount(qc);
      emit("creator_refreshed", refreshed(2, 4_000));
      expect((qc.getQueryData(STORE) as Record<string, unknown>)["7"]).toMatchObject({ seq: 2, at: 4_000 });
      emit("creator_refreshed", refreshed(1, 3_000));
      expect((qc.getQueryData(STORE) as Record<string, unknown>)["7"]).toMatchObject({ seq: 2, at: 4_000 });
      act(() => { vi.advanceTimersByTime(COALESCE_MS * 2); });
      expect(isArmed("7")).toBe(false);
      expect(keys()).toEqual([]);
      expect(qc.getQueryState(["notif-list", "7", "tip"])?.isInvalidated).toBe(false);
    });

    it("a malformed body writes no store entry", () => {
      const qc = makeTestQueryClient();
      mount(qc);
      emit("creator_refreshed", { __account_id: "7", creator_refreshed: { account_id: "7" } });
      expect(qc.getQueryData(STORE)).toBeUndefined();
    });

    it("a ping's `fresh` dispatches `confirmed`: `at` forward only, never a slot's `at`, nothing armed or read", () => {
      const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false, staleTime: 0 } } });
      const { keys } = mount(qc);
      const slot = { unread_total: { n: 4, at: 4_500 } };
      emit("creator_refreshed", { __account_id: "7", creator_refreshed: { ...snap(2, 4_000), values: slot } });
      emit("ping", { ts: 9.9, fresh: { "7": 9_000, "8": 9_000 } });
      const held = () => (qc.getQueryData(STORE) as Record<string, Record<string, unknown>>);
      expect(held()["7"]).toMatchObject({ seq: 2, at: 9_000, now: 9_900, values: slot });
      expect(held()).not.toHaveProperty("8");
      emit("ping", { ts: 10.9, fresh: { "7": 8_000 } });
      expect(held()["7"]).toMatchObject({ at: 9_000, now: 9_900 });
      expect(isArmed("7")).toBe(false);
      expect(keys()).toEqual([]);
    });

    it("a ping with no store held writes no entry", () => {
      const qc = makeTestQueryClient();
      mount(qc);
      emit("ping", { ts: 9.9, fresh: { "7": 9_000 } });
      expect(qc.getQueryData(STORE)).toBeUndefined();
    });

    it("a missed `creator_refreshed` replayed on reconnect is applied, `at` kept at the max", () => {
      const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false, staleTime: 0 } } });
      mount(qc);
      emit("creator_refreshed", refreshed(2, 4_000));
      emit("ping", { ts: 9.9, fresh: { "7": 9_000 } });
      emit("creator_refreshed", { __account_id: "7", creator_refreshed: { ...snap(3, 6_000), live: "down" } });
      expect((qc.getQueryData(STORE) as Record<string, unknown>)["7"]).toMatchObject({ seq: 3, live: "down", at: 9_000 });
    });
  });

  describe("resync (the rings could not replay what the tab missed)", () => {
    const snap = (seq: number, at: number) => ({
      account_id: "c1", boot: 1000, seq, now: 5_000, at, cycle_s: 600, live: "up", live_since: null, values: {},
    });
    afterEach(() => { mockUser = null; vi.restoreAllMocks(); });

    it("refetches the accounts lists and reseeds the store from the new answer", async () => {
      vi.useRealTimers();
      mockUser = { user_id: "owner-A", username: "owner-a" };
      const get = vi.spyOn(relay, "get")
        .mockResolvedValueOnce({ accounts: [{ id: "c1", freshness: snap(1, 4_000) }], active_account_id: "c1" })
        .mockResolvedValueOnce({ accounts: [{ id: "c1", freshness: snap(4, 6_000) }], active_account_id: "c1" });
      const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
      renderHook(() => { useAccountStateEvents(); useAccounts(); }, {
        wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>,
      });
      const held = () => (qc.getQueryData(["creator-freshness", "owner-A"]) as Record<string, unknown> | undefined)?.c1;
      await waitFor(() => expect(held()).toMatchObject({ seq: 1, at: 4_000 }));
      emit("resync");
      await waitFor(() => expect(held()).toMatchObject({ seq: 4, at: 6_000 }));
      expect(get.mock.calls.map(([path]) => path)).toEqual(["/admin/accounts", "/admin/accounts"]);
    });
  });

  describe("ping `badge` (a Badge version the tab missed)", () => {
    const snap = (seq: number, v: number) => ({
      account_id: "c1", boot: 1000, seq, now: 5_000, at: 4_000, cycle_s: 600, live: "up", live_since: null,
      values: { unread_total: { n: 2, at: 4_000, v, grey: null } },
    });
    afterEach(() => { mockUser = null; vi.restoreAllMocks(); });

    it("one behind ping refetches the accounts answer once (its seed catches up); an equal ping none", async () => {
      vi.useRealTimers();
      mockUser = { user_id: "owner-A", username: "owner-a" };
      const get = vi.spyOn(relay, "get")
        .mockResolvedValueOnce({ accounts: [{ id: "c1", freshness: snap(1, 3) }], active_account_id: "c1" })
        .mockResolvedValueOnce({ accounts: [{ id: "c1", freshness: snap(2, 4) }], active_account_id: "c1" });
      const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
      renderHook(() => { useAccountStateEvents(); useAccounts(); }, {
        wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>,
      });
      const held = () => (qc.getQueryData(["creator-freshness", "owner-A"]) as Record<string, Record<string, unknown>> | undefined)?.c1;
      const calls = () => get.mock.calls.filter(([path]) => path === "/admin/accounts").length;
      await waitFor(() => expect(held()).toMatchObject({ seq: 1 }));
      emit("ping", { ts: 9.9, fresh: {}, badge: { c1: 3 } });
      await new Promise((r) => setTimeout(r, 20));
      expect(calls()).toBe(1);
      emit("ping", { ts: 29.9, fresh: {}, badge: { c1: 4 } });
      await waitFor(() => expect(held()).toMatchObject({ seq: 2 }));
      emit("ping", { ts: 49.9, fresh: {}, badge: { c1: 4 } });
      await new Promise((r) => setTimeout(r, 20));
      expect(calls()).toBe(2);
    });
  });

  it("invalidates account-state queries at once", () => {
    const { keys } = mount();
    emit("proxy_switched", { __account_id: "7", proxy_switched: { proxied: true } });
    expect(keys()).toEqual([["proxies"], ["accounts"]]);
  });

  it("re-arms the SSE-relaxed polls when the stream drops, not on first connect", () => {
    const { keys } = mount();
    act(() => { for (const fn of stateListeners) fn(true); });
    expect(keys()).toEqual([]);
    act(() => { for (const fn of stateListeners) fn(false); });
    act(() => { vi.advanceTimersByTime(DROP_GRACE_MS); });
    expect(keys()).toContainEqual(["scheduled-sends"]);
    expect(keys()).toContainEqual(["automation-rules"]);
  });

  it("does not re-arm them when Idle mode closed the stream, nor on its reopen", () => {
    const { keys } = mount();
    act(() => { for (const fn of stateListeners) fn(true); });
    paused = true;
    act(() => { for (const fn of stateListeners) fn(false); });
    act(() => { vi.advanceTimersByTime(DROP_GRACE_MS); });
    paused = false;
    act(() => { for (const fn of stateListeners) fn(true); });
    expect(keys()).toEqual([]);
  });

  it("refetches roster-counts once on a sustained drop and once more on the reconnect, nothing else on the reconnect", () => {
    const { keys } = mount();
    const roster = () => keys().filter((k) => JSON.stringify(k) === '["roster-counts"]').length;
    act(() => { for (const fn of stateListeners) fn(true); });
    act(() => { for (const fn of stateListeners) fn(false); });
    act(() => { vi.advanceTimersByTime(DROP_GRACE_MS); });
    expect(roster()).toBe(1);
    const atDrop = keys().length;
    act(() => { for (const fn of stateListeners) fn(true); });
    expect(keys().slice(atDrop)).toEqual([["roster-counts"]]);
    act(() => { for (const fn of stateListeners) fn(false); });
    act(() => { vi.advanceTimersByTime(DROP_GRACE_MS); });
    act(() => { for (const fn of stateListeners) fn(true); });
    expect(roster()).toBe(4);
  });

  describe("Cells", () => {
    const CACHED = [["chat-messages", "20", "5"], ["chat-messages", "10", "5"], ["roster-counts"], ["scheduled-sends", "20"],
      ["scheduled-sends", "10"], ["scheduled-sends"]];
    const hit = (qc: QueryClient, spy: { mock: { calls: unknown[][] } }) => {
      const preds = spy.mock.calls.map(([f]) => (f as { predicate?: (q: unknown) => boolean }).predicate).filter(Boolean);
      return qc.getQueryCache().findAll().filter((q) => preds.some((p) => p!(q))).map((q) => q.queryKey);
    };
    const seeded = () => {
      cells = true;
      const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
      for (const k of CACHED) qc.setQueryData(k, 1);
      return qc;
    };

    it("a Cell's resync tags the on-screen reads it refetches as resync work; others and a later chatter refetch stay user", () => {
      const qc = seeded();
      const seen: Array<[unknown, boolean]> = [];
      const q = (k: readonly unknown[]) => qc.getQueryCache().find({ queryKey: k, exact: true });
      const watch = (queryKey: readonly unknown[]) =>
        new QueryObserver(qc, { queryKey, queryFn: () => { seen.push([queryKey[1], resyncPending(q(queryKey))]); return 1; }, staleTime: Infinity })
          .subscribe(() => {});
      const offs = [watch(["chat-messages", "20", "5"]), watch(["chat-messages", "10", "5"])];
      mount(qc).spy.mockRestore();
      emit("resync", { accounts: ["20"], cell: "s02" });
      expect(seen).toEqual([["20", true]]);
      act(() => { void qc.invalidateQueries({ queryKey: ["chat-messages"] }); });
      expect(seen.slice(1)).toEqual([["20", false], ["10", false]]);
      offs.forEach((off) => off());
    });

    it("a Cell's resync refetches only its Creators' reads", () => {
      const qc = seeded();
      const { spy } = mount(qc);
      emit("resync", { accounts: ["20"], cell: "s02", data_gen: 3 });
      expect(hit(qc, spy)).toEqual([["chat-messages", "20", "5"], ["scheduled-sends", "20"]]);
    });

    it("two Cells resyncing inside the window both refetch at its end", () => {
      const qc = seeded();
      const { spy } = mount(qc);
      emit("resync", { accounts: ["20"], cell: "s02" });
      spy.mockClear();
      emit("resync", { accounts: ["10"], cell: "s01" });
      expect(hit(qc, spy)).toEqual([]);
      act(() => { vi.advanceTimersByTime(RESYNC_MIN_MS); });
      expect(hit(qc, spy)).toEqual([["chat-messages", "10", "5"], ["scheduled-sends", "10"]]);
    });

    const money = (keys: () => unknown[]) => keys().filter((k) => Array.isArray(k) && k[0] === "notif-list");

    it("a Cell's resync refreshes only that Cell's money lists, once per account per window", () => {
      const qc = seeded();
      const { spy, keys } = mount(qc);
      emit("resync", { accounts: ["20"], cell: "s02" });
      expect(money(keys)).toEqual([["notif-list", "20"]]);
      spy.mockClear();
      emit("resync", { accounts: ["10"], cell: "s01" });
      emit("resync", { accounts: ["10"], cell: "s01" });
      expect(money(keys)).toEqual([]);
      act(() => { vi.advanceTimersByTime(RESYNC_MIN_MS); });
      expect(money(keys)).toEqual([["notif-list", "10"]]);
    });

    it("a model stream's resync refreshes the money list of every Creator on its Cell; chats stay the named one's", () => {
      extraPlaced = [{ platform: "onlyfans", account_id: "30", cell: "s01" }];
      const qc = seeded();
      qc.setQueryData(["chat-messages", "30", "5"], 1);
      qc.setQueryData(["notif-list", "30", "tip"], 1);
      const { spy, keys } = mount(qc);
      emit("resync", { accounts: ["10"], cell: "s01" });
      expect(money(keys)).toEqual([["notif-list", "10"], ["notif-list", "30"]]);
      expect(hit(qc, spy)).toEqual([["chat-messages", "10", "5"], ["scheduled-sends", "10"]]);
    });

    it("a resync stamped with one Creator touches only that Creator, on control's own Cell too", () => {
      extraPlaced = [{ platform: "onlyfans", account_id: "30", cell: "s01" }];
      control = "s01";
      const qc = seeded();
      const { spy, keys } = mount(qc);
      emit("resync", { accounts: ["10"], cell: "s01", __account_id: "10" });
      expect(money(keys)).toEqual([["notif-list", "10"]]);
      expect(hit(qc, spy)).toEqual([["chat-messages", "10", "5"], ["scheduled-sends", "10"]]);
    });

    it.each([[true, []], [false, [["chat-messages", "20", "5"], ["scheduled-sends", "20"]]]])(
      "no Cell map, Cells on = %s: which chats a resync refetches", (on, want) => {
        mapLoaded = false;
        refresh.mockResolvedValue(undefined);
        const qc = seeded();
        cells = on;
        qc.setQueryData(rosterKey({ kind: "chatter" }), [{ account_id: "10" }, { account_id: "20" }]);
        const { spy } = mount(qc);
        emit("resync", { accounts: ["20"], __account_id: "20" });
        expect(hit(qc, spy)).toEqual(want);
      });

    it("only an unstamped resync refetches reads that name no Creator it knows", () => {
      const qc = seeded();
      for (const k of [["of-profile", "10"], ["of-profile", "20"]]) qc.setQueryData(k, 1);
      const { spy } = mount(qc);
      const profiles = () => hit(qc, spy).filter((k) => k[0] === "of-profile");
      emit("resync", { accounts: ["20"], cell: "s02", __account_id: "20" });
      expect(profiles()).toEqual([["of-profile", "20"]]);
      spy.mockClear();
      emit("resync", { accounts: ["20"], cell: "s02", __account_id: "20" });
      emit("resync", { accounts: ["20"], cell: "s02" });
      act(() => { vi.advanceTimersByTime(RESYNC_MIN_MS); });
      expect(profiles()).toEqual([["of-profile", "10"], ["of-profile", "20"]]);
    });

    it("with the Cell map not loaded, a Cell's resync refreshes only the Creators it names, never the bare money prefix", () => {
      mapLoaded = false;
      refresh.mockResolvedValue(undefined);
      const qc = seeded();
      const { keys } = mount(qc);
      emit("resync", { accounts: ["20"], cell: "s02" });
      emit("resync", { accounts: ["10"], cell: "s01", data_gen: 2 });
      act(() => { vi.advanceTimersByTime(RESYNC_MIN_MS); });
      expect(money(keys)).toEqual([["notif-list", "20"], ["notif-list", "10"]]);
    });

    it("control's resync refetches agency reads only", () => {
      const qc = seeded();
      const { spy } = mount(qc);
      emit("resync", { accounts: [], cell: "c0" });
      expect(hit(qc, spy)).toEqual([["roster-counts"], ["scheduled-sends"]]);
    });

    it("a Cell's drop re-arms only its Creators' polled reads; the no-Cell drop path stays off", () => {
      const qc = seeded();
      const { spy } = mount(qc);
      act(() => { for (const fn of stateListeners) fn(true); });
      act(() => { for (const fn of streamListeners) fn({ connected: true, accounts: ["20"] }); });
      act(() => { for (const fn of streamListeners) fn({ connected: false, accounts: ["20"] }); });
      act(() => { for (const fn of stateListeners) fn(false); });
      act(() => { vi.advanceTimersByTime(DROP_GRACE_MS); });
      expect(hit(qc, spy)).toEqual([["scheduled-sends", "20"]]);
    });

    it("cancels grace timer per account when placement narrows on recovery and refreshes roster-counts after a sustained Cell drop", () => {
      const qc = seeded();
      const { keys } = mount(qc);
      act(() => { for (const fn of streamListeners) fn({ connected: true, accounts: ["10", "20"] }); });
      emit("chat_bumped", { chat_bumped: { fan_id: "1", message_id: "m1" }, __account_id: "10" });
      emit("chat_bumped", { chat_bumped: { fan_id: "2", message_id: "m2" }, __account_id: "20" });

      act(() => { for (const fn of streamListeners) fn({ connected: false, accounts: ["10", "20"] }); });
      act(() => { vi.advanceTimersByTime(2_000); });
      act(() => { for (const fn of streamListeners) fn({ connected: true, accounts: ["10"] }); });
      emit("chat_bumped", { chat_bumped: { fan_id: "3", message_id: "m3" }, __account_id: "10" });

      act(() => { vi.advanceTimersByTime(DROP_GRACE_MS); });
      const bumps = qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY);
      expect(pendingCount(bumps, "10")).toBe(2);
      expect(pendingCount(bumps, "20")).toBe(0);

      const beforeRecovery = keys().length;
      act(() => { for (const fn of streamListeners) fn({ connected: true, accounts: ["20"] }); });
      expect(keys().slice(beforeRecovery)).toContainEqual(["roster-counts"]);
    });

    it("invalidates agency reads on a sustained empty Control stream drop and refreshes roster-counts on recovery", () => {
      const qc = seeded();
      const { spy, keys } = mount(qc);
      act(() => { for (const fn of streamListeners) fn({ connected: true, accounts: [] }); });
      act(() => { for (const fn of streamListeners) fn({ connected: false, accounts: [] }); });
      act(() => { vi.advanceTimersByTime(DROP_GRACE_MS); });
      expect(hit(qc, spy)).toEqual([["roster-counts"], ["scheduled-sends"]]);

      const beforeRecovery = keys().length;
      act(() => { for (const fn of streamListeners) fn({ connected: true, accounts: [] }); });
      expect(keys().slice(beforeRecovery)).toContainEqual(["roster-counts"]);
    });
  });

  it("chat_read_changed flips the fan's row in every cached list holding the Creator, All Models included; no read", () => {
    const qc = makeTestQueryClient();
    const row = (aid: string, fid: number, unread: boolean) =>
      ({ __accountId: aid, withUser: { id: fid }, hasUnread: unread, unreadMessagesCount: unread ? 1 : 0 });
    const lists = {
      model: ["chats", "model", "a1", null, null, null, 25],
      unread: ["chats", "model", "a1", "unread", null, null, 25],
      all: ["chats", "all", "a1,a2", null, null, null, 25],
      other: ["chats", "model", "a2", null, null, null, 25],
    };
    const seed = { pages: [{ rows: [row("a1", 7, true), row("a1", 8, true)], hasMore: false }], pageParams: [0] };
    for (const k of [lists.model, lists.unread]) qc.setQueryData(k, seed);
    qc.setQueryData(lists.all, { pages: [{ rows: [row("a2", 7, true), row("a1", 7, true)], hasMore: false }], pageParams: [0] });
    qc.setQueryData(lists.other, { pages: [{ rows: [row("a2", 7, true)], hasMore: false }], pageParams: [0] });
    const before = Object.fromEntries(Object.entries(lists).map(([n, k]) => [n, qc.getQueryData(k)]));
    const { spy } = mount(qc);
    const unreadOf = (k: unknown[]) => (qc.getQueryData(k) as typeof seed).pages[0].rows
      .map((c) => `${c.__accountId}:${c.withUser.id}:${c.hasUnread ? 1 : 0}`);

    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 9, unread: 0, at: 1 } });
    for (const [n, k] of Object.entries(lists)) expect(qc.getQueryData(k)).toBe(before[n]);

    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 7, unread: 0, at: 1 } });
    expect(unreadOf(lists.model)).toEqual(["a1:7:0", "a1:8:1"]);
    expect(unreadOf(lists.unread)).toEqual(["a1:8:1"]);
    expect(unreadOf(lists.all)).toEqual(["a2:7:1", "a1:7:0"]);
    expect(qc.getQueryData(lists.other)).toBe(before.other);

    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: "all", unread: 0, at: 2 } });
    expect(unreadOf(lists.model)).toEqual(["a1:7:0", "a1:8:0"]);
    expect(unreadOf(lists.unread)).toEqual([]);
    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 8, unread: 1, at: 3 } });
    expect(unreadOf(lists.unread)).toEqual(["a1:8:1"]);
    expect(unreadOf(lists.model)).toEqual(["a1:7:0", "a1:8:1"]);
    expect(spy).not.toHaveBeenCalled();
  });

  it("chat_read_changed refetches roster-counts for a Creator with no live total, at most once per window", () => {
    const { keys } = mount();
    const slot = (id: string, unread_total: object | null) => emit("creator_refreshed", {
      creator_refreshed: { account_id: id, boot: 1, seq: 1, now: 1, values: { unread_total } },
    });
    const read = (id: string, at: number) =>
      emit("chat_read_changed", { __account_id: id, chat_read_changed: { fan_id: 7, unread: 0, at } });
    slot("lf", null);
    slot("of", { n: 1, at: 1 });
    read("of", 1);
    expect(keys()).toEqual([]);
    read("lf", 1);
    expect(keys()).toEqual([["roster-counts"]]);
    read("lf", 2);
    read("lf", 3);
    expect(keys()).toHaveLength(1);
    act(() => { vi.advanceTimersByTime(COALESCE_MS); });
    expect(keys()).toEqual([["roster-counts"], ["roster-counts"]]);
  });

  it("chat_restrict_changed writes the fan's restrict flags into every cached list and his OF user; no OF read", () => {
    const qc = makeTestQueryClient();
    const restricted = {
      __accountId: "a1", withUser: { id: 7, isRestricted: true, badgeExcluded: true },
      canSendMessage: false, canNotSendReason: "muted",
    };
    const model = ["chats", "model", "a1", null, null, null, 25];
    const all = ["chats", "all", "a1,a2", null, null, null, 25];
    const other = ["chats", "model", "a2", null, null, null, 25];
    for (const k of [model, all]) qc.setQueryData(k, { pages: [{ rows: [restricted], hasMore: false }], pageParams: [0] });
    qc.setQueryData(other, { pages: [{ rows: [{ ...restricted, __accountId: "a2" }], hasMore: false }], pageParams: [0] });
    const otherBefore = qc.getQueryData(other);
    qc.setQueryData(["of-user", "a1", 7, "full"], { id: 7, isRestricted: true });
    const { keys } = mount(qc);
    const rowOf = (k: unknown[]) => (qc.getQueryData(k) as { pages: { rows: typeof restricted[] }[] }).pages[0].rows[0];

    emit("chat_restrict_changed", { __account_id: "a1", chat_restrict_changed: { fan_id: 7, restricted: false } });
    for (const k of [model, all]) {
      expect(rowOf(k)).toEqual({ __accountId: "a1", withUser: { id: 7 }, canSendMessage: true, canNotSendReason: null });
    }
    expect(qc.getQueryData(other)).toBe(otherBefore);
    expect(qc.getQueryData(["of-user", "a1", 7, "full"])).toEqual({ id: 7, isRestricted: false });
    expect(keys()).toEqual([["automation-restrict", "a1"]]);

    emit("chat_restrict_changed", { __account_id: "a1", chat_restrict_changed: { fan_id: "7", restricted: true } });
    expect(rowOf(model)).toEqual(restricted);
    expect(qc.getQueryData(["of-user", "a1", 7, "full"])).toEqual({ id: 7, isRestricted: true });
  });

  it.each<[string, Record<string, unknown>, boolean[]]>([
    ["one row read flips that row", { id: "42", type: null }, [true, false, false]],
    ["a tab read flips that tab's rows", { id: null, type: "tip" }, [false, true, false]],
    ["a read of everything flips every row", { id: null, type: null }, [true, true, true]],
  ])("notif_counts_changed writes every chatter's counts; %s; no OF read", (_n, body, want) => {
    const qc = makeTestQueryClient();
    const rows = [
      { id: 42, type: "subscribed", isRead: false }, { id: 43, type: "tip", isRead: false },
      { id: 44, type: "purchases", isRead: false },
    ];
    qc.setQueryData(["notif-list", "a1", null], rows);
    qc.setQueryData(["of-notif-count", "a1"], { all: 3, subscribed: 1, tip: 1, purchases: 1 });
    qc.setQueryData(["of-notif-count", "a2"], { all: 9 });
    const { keys } = mount(qc);
    emit("notif_counts_changed", { __account_id: "a1", notif_counts_changed: { counters: { all: 2, tip: 0 }, ...body } });
    expect(qc.getQueryData(["of-notif-count", "a1"])).toEqual({ all: 2, tip: 0 });
    expect(qc.getQueryData(["of-notif-count", "a2"])).toEqual({ all: 9 });
    expect((qc.getQueryData(["notif-list", "a1", null]) as typeof rows).map((r) => r.isRead)).toEqual(want);
    expect(keys()).toEqual([]);
  });

  it("chat_read_changed older than a list's read (a replay after reconnect) leaves that list alone", () => {
    const qc = makeTestQueryClient();
    const row = (fid: number, unread: boolean) =>
      ({ __accountId: "a1", withUser: { id: fid }, hasUnread: unread, unreadMessagesCount: unread ? 1 : 0 });
    const key = ["chats", "model", "a1", null, null, null, 25];
    qc.setQueryData(key, { pages: [{ rows: [row(7, true)], hasMore: false, askedAt: 5_000 }], pageParams: [0] });
    const before = qc.getQueryData(key);
    mount(qc);
    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 7, unread: 0, at: 4_999 } });
    expect(qc.getQueryData(key)).toBe(before);
    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 7, unread: 0, at: 5_001 } });
    expect((qc.getQueryData(key) as { pages: { rows: { hasUnread: boolean }[] }[] }).pages[0].rows[0].hasUnread).toBe(false);
  });

  it("flips order by their Relay stamp per fan, not by arrival; a mark-all leaves a fan flipped after it (W30-mu #44)", () => {
    const qc = makeTestQueryClient();
    const row = (fid: number, unread: boolean) =>
      ({ __accountId: "a1", withUser: { id: fid }, hasUnread: unread, unreadMessagesCount: unread ? 1 : 0 });
    const key = ["chats", "model", "a1", null, null, null, 25];
    qc.setQueryData(key, { pages: [{ rows: [row(7, false), row(8, false), row(9, true)], hasMore: false, askedAt: 1 }],
      pageParams: [0] });
    mount(qc);
    const unreadOf = () => (qc.getQueryData(key) as { pages: { rows: ReturnType<typeof row>[] }[] }).pages[0].rows
      .map((c) => `${c.withUser.id}:${c.hasUnread ? 1 : 0}`);
    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 7, unread: 1, at: 200 } });
    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 7, unread: 0, at: 100 } });
    expect(unreadOf()).toEqual(["7:1", "8:0", "9:1"]);
    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 8, unread: 1, at: 300 } });
    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: "all", unread: 0, at: 250 } });
    expect(unreadOf()).toEqual(["7:0", "8:1", "9:0"]);
    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 9, unread: 1, at: 240 } });
    expect(unreadOf()).toEqual(["7:0", "8:1", "9:0"]);
  });

  it("this tab's own flip records no stamp: a newer remote flip the Relay stamped before the tab's clock applies (W30-mu #50)", () => {
    const qc = makeTestQueryClient();
    const key = ["chats", "model", "a1", null, null, null, 25];
    qc.setQueryData(key, { pages: [{ rows: [{ __accountId: "a1", withUser: { id: 7 }, hasUnread: false,
      unreadMessagesCount: 0 }], hasMore: false, askedAt: 1 }], pageParams: [0] });
    mount(qc);
    const unread = () => (qc.getQueryData(key) as { pages: { rows: { hasUnread: boolean }[] }[] }).pages[0].rows[0]
      .hasUnread;
    flipCachedReadState(qc, "a1", { fanId: 7, unread: true, at: 500 }, { own: true });
    expect(unread()).toBe(true);
    emit("chat_read_changed", { __account_id: "a1", chat_read_changed: { fan_id: 7, unread: 0, at: 400 } });
    expect(unread()).toBe(false);
  });
});

describe("read-flip stamps over a long shift", () => {
  it("keeps at most MAX_FAN_FLIPS fans per account and still orders newer flips", () => {
    const qc = makeTestQueryClient();
    for (let fan = 0; fan < 2100; fan++) flipCachedReadState(qc, "a1", { fanId: fan, unread: false, at: 1_000 + fan });
    expect(fanFlipCountForTests(qc, "a1")).toBe(MAX_FAN_FLIPS);
    expect(flipCachedReadState(qc, "a1", { fanId: 2099, unread: true, at: 500 })).toBeUndefined();
    expect(flipCachedReadState(qc, "a1", { fanId: 2099, unread: true, at: 9_000 })?.at).toBe(9_000);
    expect(fanFlipCountForTests(qc, "a1")).toBe(MAX_FAN_FLIPS);
  });
});

describe("chat_bumped: the tab's +1 the moment a fan writes", () => {
  beforeEach(() => {
    vi.useFakeTimers(); handlers.clear(); stateListeners.clear(); streamListeners.clear(); paused = false; cells = false;
  });
  afterEach(() => { vi.useRealTimers(); });
  const bumped = (fan: string, mid: string, was_unread: boolean | null = null) =>
    emit("chat_bumped", { chat_bumped: { fan_id: fan, message_id: mid, was_unread }, __account_id: "10" });
  const held = (qc: QueryClient) => pendingCount(qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY), "10");

  it("adds one per fan, ignores an already-unread chat, and clears on read, reply, a newer count or a drop", () => {
    const qc = makeTestQueryClient();
    mount(qc);
    bumped("1", "m1");
    bumped("1", "m2");
    bumped("2", "m3", true);
    expect(held(qc)).toBe(1);
    emit("chat_read_changed", { chat_read_changed: { fan_id: 1, unread: 0, at: 5 }, __account_id: "10" });
    expect(held(qc)).toBe(0);
    bumped("3", "m4");
    emit("chat_responded", { chat_responded: { fan_id: 3, by: "", at: 6 }, __account_id: "10" });
    expect(held(qc)).toBe(0);
    const refreshed = (seq: number, unread_total?: object) => emit("creator_refreshed", {
      creator_refreshed: { account_id: "10", boot: 1, seq, now: seq, values: { notif_count: 1, unread_total } },
    });
    refreshed(1, { n: 2, at: 1, amber: 0 });
    bumped("4", "m5");
    refreshed(3, { n: 2, at: 2, amber: 1 });
    expect(held(qc), "an amber-only refresh sent before the DM's adjust keeps the +1").toBe(1);
    refreshed(4, { n: 3, at: 3, amber: 1 });
    expect(held(qc)).toBe(0);
    bumped("5", "m6");
    act(() => {
      for (const fn of streamListeners) fn({ connected: false, accounts: ["10"] });
      vi.advanceTimersByTime(DROP_GRACE_MS);
    });
    expect(held(qc)).toBe(0);
  });

  it.each([
    [["10"], [0, 1]],
    [[], [1, 1]],
    [null, [0, 0]],
  ] as const)("resets pending bumps on a disconnect for accounts %j", (accounts, expected) => {
    const qc = makeTestQueryClient();
    mount(qc);
    bumped("1", "m1");
    emit("chat_bumped", { chat_bumped: { fan_id: "2", message_id: "m2" }, __account_id: "20" });
    act(() => {
      for (const fn of streamListeners) fn({ connected: false, accounts });
      vi.advanceTimersByTime(DROP_GRACE_MS);
    });
    const bumps = qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY);
    expect([pendingCount(bumps, "10"), pendingCount(bumps, "20")]).toEqual(expected);
  });

  it("a badges stream's resync resets that Cell's +1s and refetches roster-counts and the money list, once each", () => {
    cells = true;
    badgesCells.add("s03");
    refresh.mockClear();
    const qc = makeTestQueryClient();
    const { keys } = mount(qc);
    emit("chat_bumped", { chat_bumped: { fan_id: "1", message_id: "a1" }, __account_id: "10" });
    emit("chat_bumped", { chat_bumped: { fan_id: "2", message_id: "b1" }, __account_id: "20" });
    emit("resync", { accounts: ["20"], cell: "s03", data_gen: 2 });
    act(() => { vi.advanceTimersByTime(2 * RESYNC_MIN_MS); });
    const bumps = qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY);
    expect([pendingCount(bumps, "10"), pendingCount(bumps, "20")]).toEqual([1, 0]);
    expect(keys()).toEqual([["roster-counts"], ["notif-list", "20"]]);
    expect(refresh).not.toHaveBeenCalled();
    badgesCells.clear();
  });

  it("a burst of badges resyncs refetches the money list once now and once at the throttle's end", () => {
    cells = true;
    badgesCells.add("s03").add("s04");
    const qc = makeTestQueryClient();
    const { keys } = mount(qc);
    const money = () => keys().filter((k) => JSON.stringify(k) === '["notif-list","20"]').length;
    for (const cell of ["s03", "s04", "s03"]) emit("resync", { accounts: ["20"], cell, data_gen: 2 });
    expect(money()).toBe(1);
    act(() => { vi.advanceTimersByTime(RESYNC_MIN_MS); });
    expect(money()).toBe(2);
    act(() => { vi.advanceTimersByTime(3 * RESYNC_MIN_MS); });
    expect(money()).toBe(2);
    badgesCells.clear();
  });

  it.each([
    ["a read on a Creator with no live total", () => {
      emit("creator_refreshed", {
        __account_id: "10", creator_refreshed: { account_id: "10", boot: 1, seq: 1, now: 1, values: { unread_total: null } },
      });
      emit("chat_read_changed", { __account_id: "10", chat_read_changed: { fan_id: 7, unread: 0, at: 1 } });
    }],
    ["a badges stream's resync", () => {
      badgesCells.add("s03");
      emit("resync", { accounts: ["20"], cell: "s03" });
      badgesCells.clear();
    }],
  ])("%s drops the unconsumed SSR inline roster-counts", (_what, fire) => {
    resetInline();
    seedInline({ "/admin/accounts/roster-counts": Promise.resolve({ status: 200, body: "{}" }) });
    mount();
    fire();
    expect(takeInline("/admin/accounts/roster-counts")).toBeNull();
    resetInline();
  });

  it("assignment_changed and permissions_changed drop unconsumed SSR inline roster, settings, and screen bundles", () => {
    resetInline();
    seedInline({
      "/chatter/me/accounts": Promise.resolve({ status: 200, body: "[]" }),
      "/admin/accounts": Promise.resolve({ status: 200, body: "{}" }),
      "/admin/employees?include_disabled=true": Promise.resolve({ status: 200, body: "{}" }),
      "/admin/settings/applied": Promise.resolve({ status: 200, body: "{}" }),
      "/admin/screens/chat?account=1&fan=2&lacks=settings": Promise.resolve({ status: 200, body: "{}" }),
    });
    const qc = makeTestQueryClient();
    mount(qc);
    emit("assignment_changed", {});
    expect(takeInline("/chatter/me/accounts")).toBeNull();
    expect(takeInline("/admin/accounts")).toBeNull();
    expect(takeInline("/admin/employees?include_disabled=true")).toBeNull();
    expect(takeInline("/admin/settings/applied")).toBeNull();
    expect(takeInline("/admin/screens/chat?account=1&fan=2&lacks=settings")).toBeNull();

    resetInline();
    seedInline({
      "/admin/settings/applied": Promise.resolve({ status: 200, body: "{}" }),
      "/admin/screens/chat?account=1&fan=2&lacks=settings": Promise.resolve({ status: 200, body: "{}" }),
    });
    emit("permissions_changed", {});
    expect(takeInline("/admin/settings/applied")).toBeNull();
    expect(takeInline("/admin/screens/chat?account=1&fan=2&lacks=settings")).toBeNull();
    resetInline();
  });
});
