import type { Merged } from "@/lib/relayParts";
import { afterEach, beforeEach, describe, it, expect, onTestFinished, vi } from "vitest";
import { createElement, type ReactNode } from "react";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const principal = vi.hoisted(() => ({ chatter: false }));
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<object>()),
  useOptionalUser: () => (principal.chatter ? null : { user: { user_id: "u1" }, loading: false }),
}));
vi.mock("@/contexts/ChatterContext", async (orig) => ({
  ...(await orig<object>()),
  useOptionalChatter: () => (principal.chatter ? { chatter: { chatter_id: "c1" } } : null),
}));

import * as cellFlag from "@/lib/cellFlag";
import * as cellMap from "@/lib/cellMap";
import { eventBus } from "@/lib/events";
import { installFrameNotify } from "@/lib/frameNotify";
import { inlineKey, resetInline, seedInline } from "@/lib/inlineBoot";
import { relay, RelayError } from "@/lib/relay";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { dispatchCreatorFreshness } from "@/hooks/useCreatorFreshness";
import { dispatchRosterBumps, ROSTER_BUMPS_KEY, useRosterBumps } from "@/hooks/useRosterBumps";
import { parseBump, pendingCount } from "@/hooks/rosterBumps";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import {
  useFullAiAccounts,
  useHeldRosterCounts,
  useRosterCountActions,
  useRosterCountsRead,
  useRosterCounts,
  resetRosterCountsModuleState,
  ROSTER_POLL_MS,
  type RosterCountsResp,
} from "./useRosterCounts";

describe("the roster-counts cache holds the Relay's answer, nothing of the tab's own", () => {
  const KEY = ["roster-counts", "u1"] as const;
  const FULL = "/admin/accounts/roster-counts";
  const BUST = (aid: string) => `${FULL}?bust=${aid}`;
  type Answer = { resolve: (r: RosterCountsResp) => void; reject: (e: unknown) => void };
  let answers: Map<string, Answer[]>;
  let get: ReturnType<typeof vi.spyOn>;
  const qcOf = () => new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
  const wrap = (qc: QueryClient) => function Wrap({ children }: { children: ReactNode }) {
    return createElement(QueryClientProvider, { client: qc }, children);
  };
  const calls = (path: string) => get.mock.calls.filter(([p]: unknown[]) => p === path).length;
  const answer = async (path: string, r: RosterCountsResp | Error) => {
    await waitFor(() => expect(answers.get(path)?.length).toBeTruthy());
    const a = answers.get(path)!.shift()!;
    await act(async () => { if (r instanceof Error) a.reject(r); else a.resolve(r); await Promise.resolve(); });
  };
  const actions = (qc: QueryClient) => renderHook(() => useRosterCountActions(), { wrapper: wrap(qc) }).result;

  beforeEach(() => {
    resetRosterCountsModuleState();
    principal.chatter = false;
    answers = new Map();
    get = vi.spyOn(relay, "get").mockImplementation((path: string) => new Promise((resolve, reject) => {
      answers.set(path, [...(answers.get(path) ?? []), { resolve, reject } as Answer]);
    }) as never);
  });
  afterEach(() => vi.restoreAllMocks());

  it("displays a fresh unread count over the retained route answer", async () => {
    const qc = qcOf();
    vi.spyOn(eventBus, "isConnected").mockReturnValue(true);
    const cached = { value: { counts: { a: { unread: 4, owe_reply: 1 } } }, missing: [] };
    qc.setQueryData(KEY, cached);
    const read = renderHook(() => useRosterCounts(), { wrapper: wrap(qc) });
    expect(read.result.current.a.unread).toBe(4);

    const publish = (seq: number, slot: { n: number; grey?: string } | null) => act(() => {
      dispatchCreatorFreshness(qc, "u1", {
        type: "refreshed",
        body: { account_id: "a", boot: 1, seq, now: seq, values: { unread_total: slot } },
        receivedAt: seq,
      });
    });
    publish(2, { n: 0 });
    expect(read.result.current.a).toEqual({ unread: 0, owe_reply: 1 });
    expect(qc.getQueryData(KEY)).toEqual(cached);
    publish(3, { n: 4, grey: "r_unknown" });
    expect(read.result.current.a).toEqual({ unread: 0, owe_reply: 1 });
    expect(qc.getQueryData(KEY)).toEqual(cached);
    publish(4, null);
    expect(read.result.current.a.unread).toBe(4);
  });

  it("falls back to the roster response when SSE disconnects and restores the slot on reconnect", async () => {
    const qc = qcOf();
    const connected = vi.spyOn(eventBus, "isConnected").mockReturnValue(true);
    const listeners = new Set<(up: boolean) => void>();
    vi.spyOn(eventBus, "onStateChange").mockImplementation((listener) => {
      listeners.add(listener);
      listener(eventBus.isConnected());
      return () => { listeners.delete(listener); };
    });
    const setConnected = (up: boolean) => act(() => {
      connected.mockReturnValue(up);
      listeners.forEach((listener) => listener(up));
    });

    qc.setQueryData(KEY, { value: { counts: { a: { unread: 2, owe_reply: 1 } } }, missing: [] });
    dispatchCreatorFreshness(qc, "u1", {
      type: "refreshed",
      body: { account_id: "a", boot: 1, seq: 1, now: 1, values: { unread_total: { n: 4, amber: 3 } } },
      receivedAt: 1,
    });
    const read = renderHook(() => useRosterCounts(), { wrapper: wrap(qc) });
    expect(read.result.current.a).toEqual({ unread: 4, owe_reply: 3 });

    setConnected(false);
    expect(read.result.current.a).toEqual({ unread: 2, owe_reply: 1 });
    void act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    await answer(FULL, { counts: { a: { unread: 0, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.a).toEqual({ unread: 0, owe_reply: 0 }));

    setConnected(true);
    expect(read.result.current.a).toEqual({ unread: 4, owe_reply: 3 });
  });

  it("a bound chatter's badge: its group count plus a live +1, settled by the next read started after the bump", async () => {
    principal.chatter = true;
    const qc = qcOf();
    vi.spyOn(eventBus, "isConnected").mockReturnValue(true);
    const shown: (number | undefined)[] = [];
    const read = renderHook(() => {
      const r = useRosterCounts();
      shown.push(r.a?.unread);
      return r;
    }, { wrapper: wrap(qc) });
    await answer(FULL, { counts: { a: { unread: 2, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.a?.unread).toBe(2));
    await new Promise((r) => setTimeout(r, 2));
    act(() => dispatchRosterBumps(qc, parseBump({ fan_id: "7", message_id: "1" }, "a", Date.now())!));
    expect(read.result.current.a.unread).toBe(3);
    act(() => dispatchRosterBumps(qc, parseBump({ fan_id: "7", message_id: "2" }, "a", Date.now())!));
    expect(read.result.current.a.unread).toBe(3);
    await new Promise((r) => setTimeout(r, 2));
    const from = shown.length;
    await act(async () => { void qc.invalidateQueries({ queryKey: ["roster-counts"] }); });
    await answer(FULL, { counts: { a: { unread: 3, owe_reply: 0 } } });
    await waitFor(() => expect(pendingCount(qc.getQueryData(ROSTER_BUMPS_KEY), "a")).toBe(0));
    expect(read.result.current.a.unread).toBe(3);
    expect(new Set(shown.slice(from)), "no 3 → 2 → 3 dip while the new count lands").toEqual(new Set([3]));
  });

  it("a read that has no count for a Creator (no held window, Cell missing) keeps its +1", async () => {
    const qc = qcOf();
    vi.spyOn(eventBus, "isConnected").mockReturnValue(true);
    const read = renderHook(() => useRosterCounts(), { wrapper: wrap(qc) });
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.a?.unread).toBe(1));
    act(() => dispatchRosterBumps(qc, parseBump({ fan_id: "7", message_id: "1" }, "b", Date.now())!));
    expect(read.result.current.b?.unread).toBe(1);
    await new Promise((r) => setTimeout(r, 2));
    await act(async () => { void qc.invalidateQueries({ queryKey: ["roster-counts"] }); });
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 } } });
    await waitFor(() => expect(qc.getQueryState(KEY)?.fetchStatus).toBe("idle"));
    await act(async () => {});
    expect(read.result.current.b?.unread).toBe(1);
    expect(pendingCount(qc.getQueryData(ROSTER_BUMPS_KEY), "b")).toBe(1);
  });

  it("+1s inside an SSE burst are in the one cached copy at once, and the badge paints once", async () => {
    vi.useFakeTimers();
    const uninstall = installFrameNotify();
    onTestFinished(() => { uninstall(); vi.useRealTimers(); });
    const qc = qcOf();
    let renders = 0;
    const bumps = renderHook(() => { renders += 1; return useRosterBumps(); }, { wrapper: wrap(qc) });
    renders = 0;
    const counts: number[] = [];
    act(() => eventBus.runBatch(() => {
      for (let i = 1; i <= 30; i++) {
        dispatchRosterBumps(qc, parseBump({ fan_id: String(i), message_id: String(i) }, "a", i)!);
        counts.push(pendingCount(qc.getQueryData(ROSTER_BUMPS_KEY), "a"));
      }
    }));
    expect(counts).toEqual(Array.from({ length: 30 }, (_, i) => i + 1));
    await act(async () => { await vi.advanceTimersByTimeAsync(16); });
    expect(pendingCount(bumps.result.current, "a")).toBe(30);
    expect(renders).toBe(1);
  });

  it("more messages from a fan already counted leave every badge reader alone", async () => {
    const qc = qcOf();
    let renders = 0;
    renderHook(() => { renders += 1; return useRosterBumps(); }, { wrapper: wrap(qc) });
    const dm = (fan: string, id: number, unread = false) =>
      act(() => dispatchRosterBumps(qc, parseBump({ fan_id: fan, message_id: String(id), was_unread: unread }, "a", id)!));
    dm("7", 1);
    renders = 0;
    for (let id = 2; id <= 40; id++) dm("7", id);
    dm("8", 41, true);
    expect(renders).toBe(0);
    dm("9", 42);
    expect(renders).toBe(1);
  });

  it("a bust's count covers the +1s received before it started, in the same paint", async () => {
    const qc = qcOf();
    vi.spyOn(eventBus, "isConnected").mockReturnValue(true);
    const shown: (number | undefined)[] = [];
    renderHook(() => { shown.push(useRosterCounts().a?.unread); }, { wrapper: wrap(qc) });
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 } } });
    await waitFor(() => expect(shown.at(-1)).toBe(1));
    await new Promise((r) => setTimeout(r, 2));
    act(() => dispatchRosterBumps(qc, parseBump({ fan_id: "7", message_id: "1" }, "a", Date.now())!));
    expect(shown.at(-1)).toBe(2);
    await new Promise((r) => setTimeout(r, 2));
    const from = shown.length;
    const done = actions(qc).current.refreshOne("a");
    await answer(BUST("a"), { counts: { a: { unread: 2, owe_reply: 0 } } });
    await act(async () => { await done; });
    await waitFor(() => expect(pendingCount(qc.getQueryData(ROSTER_BUMPS_KEY), "a")).toBe(0));
    expect(new Set(shown.slice(from))).toEqual(new Set([2]));
  });

  it("a full answer replaces the cached one as is: no merge with a prior entry", async () => {
    const qc = qcOf();
    qc.setQueryData(KEY, { value: { counts: { a: { unread: 4, owe_reply: 1 }, b: { unread: 2, owe_reply: 0 } } }, missing: [] });
    const read = renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    void act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    const server = { counts: { a: { unread: 0, owe_reply: 0 } } };
    await answer(FULL, server);
    await waitFor(() => expect(read.result.current.counts).toEqual(server.counts));
    expect(qc.getQueryData(KEY)).toMatchObject({ value: server, missing: [], sinceOf: { a: expect.any(Number) } });
  });

  it("two concurrent refreshOne for one Creator: one ?bust=, only that Creator written as answered", async () => {
    const qc = qcOf();
    const other = { unread: 7, owe_reply: 0 };
    qc.setQueryData(KEY, { value: { counts: { a: { unread: 4, owe_reply: 1 }, b: other } }, missing: [] });
    const r = actions(qc);
    let both!: Promise<unknown>;
    act(() => { both = Promise.all([r.current.refreshOne("a"), r.current.refreshOne("a")]); });
    await answer(BUST("a"), { counts: { a: { unread: 1, owe_reply: 2 }, b: { unread: 0, owe_reply: 0 } } });
    await act(async () => { await both; });
    expect(calls(BUST("a"))).toBe(1);
    expect(qc.getQueryData<Merged<RosterCountsResp>>(KEY)?.value.counts).toEqual({ a: { unread: 1, owe_reply: 2 }, b: other });
  });

  it("queued refreshOne calls during an in-flight bust add one follow-up bust; only that Creator is written", async () => {
    const qc = qcOf();
    const other = { unread: 7, owe_reply: 0 };
    qc.setQueryData(KEY, { value: { counts: { a: { unread: 4, owe_reply: 1 }, b: other } }, missing: [] });
    const r = actions(qc);
    const queued = { queue: true };
    let all!: Promise<unknown>;
    act(() => { all = Promise.all([r.current.refreshOne("a", queued), r.current.refreshOne("a", queued), r.current.refreshOne("a", queued)]); });
    await answer(BUST("a"), { counts: { a: { unread: 1, owe_reply: 2 }, b: { unread: 0, owe_reply: 0 } } });
    await answer(BUST("a"), { counts: { a: { unread: 0, owe_reply: 2 }, b: { unread: 0, owe_reply: 0 } } });
    await act(async () => { await all; });
    expect(calls(BUST("a"))).toBe(2);
    expect(qc.getQueryData<Merged<RosterCountsResp>>(KEY)?.value.counts).toEqual({ a: { unread: 0, owe_reply: 2 }, b: other });
  });

  it("no client cooldown: a refreshOne right after one landed busts again (the Relay's Hover cooldown is the budget)", async () => {
    const qc = qcOf();
    qc.setQueryData(KEY, { value: { counts: { a: { unread: 0, owe_reply: 0 }, b: { unread: 5, owe_reply: 0 } } }, missing: [] });
    const r = actions(qc);
    for (const unread of [1, 2]) {
      let p!: Promise<void>;
      act(() => { p = r.current.refreshOne("a"); });
      await answer(BUST("a"), { counts: { a: { unread, owe_reply: 0 } } });
      await act(async () => { await p; });
    }
    expect(calls(BUST("a"))).toBe(2);
    expect(qc.getQueryData<Merged<RosterCountsResp>>(KEY)?.value.counts.a).toEqual({ unread: 2, owe_reply: 0 });
  });

  it("cold non-Cell DM bust leaves cache empty so opening the drawer fetches every Creator", async () => {
    const qc = qcOf();
    const r = actions(qc);
    let p!: Promise<void>;
    act(() => { p = r.current.refreshOne("a", { fallbackToAll: false, queue: true }); });
    await answer(BUST("a"), { counts: { a: { unread: 1, owe_reply: 0 } } });
    await act(async () => { await p; });
    expect(qc.getQueryData(KEY)).toBeUndefined();

    const read = renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    await waitFor(() => expect(calls(FULL)).toBe(1));
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 }, b: { unread: 4, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.counts).toEqual({
      a: { unread: 1, owe_reply: 0 },
      b: { unread: 4, owe_reply: 0 },
    }));
  });

  it("a failed bust resolves and leaves the cache untouched", async () => {
    const qc = qcOf();
    const held = { value: { counts: { a: { unread: 4, owe_reply: 1 } } }, missing: [] };
    qc.setQueryData(KEY, held);
    const r = actions(qc);
    let p!: Promise<void>;
    act(() => { p = r.current.refreshOne("a"); });
    await answer(BUST("a"), new Error("relay 502"));
    await act(async () => { await expect(p).resolves.toBeUndefined(); });
    expect(qc.getQueryData(KEY)).toBe(held);
  });

  it("a cold Cell acknowledgement bust never cancels the mounted fan-out and lands on top of its older answer", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    vi.spyOn(cellMap, "perCreatorCell").mockImplementation(async (read) => [
      { cell: "s02", control: false, ok: true, value: await read("s02") },
    ]);
    const qc = qcOf();
    const read = renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    expect(read.result.current.settled).toBe(false);
    await waitFor(() => expect(calls(FULL)).toBe(1));
    const r = actions(qc);
    let p!: Promise<void>;
    act(() => { p = r.current.refreshOne("a", { fallbackToAll: false, queue: true }); });
    await answer(BUST("a"), { counts: { a: { unread: 3, owe_reply: 0 } } });
    await act(async () => { await p; });
    expect(qc.getQueryData(KEY)).toBeUndefined();
    expect(read.result.current.settled).toBe(false);
    await answer(FULL, { counts: { a: { unread: 0, owe_reply: 0 }, b: { unread: 4, owe_reply: 1 } } });
    const counts = { a: { unread: 3, owe_reply: 0 }, b: { unread: 4, owe_reply: 1 } };
    await waitFor(() => expect(read.result.current).toMatchObject({ counts, settled: true }));
    expect(calls(FULL)).toBe(1);
  });

  it("an acknowledgement bust never overwrites a full read that started after it", async () => {
    const qc = qcOf();
    const read = renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    await answer(FULL, { counts: { a: { unread: 4, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.counts.a).toEqual({ unread: 4, owe_reply: 0 }));
    const r = actions(qc);
    let p!: Promise<void>;
    act(() => { p = r.current.refreshOne("a", { fallbackToAll: false, queue: true }); });
    await waitFor(() => expect(calls(BUST("a"))).toBe(1));
    act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    await waitFor(() => expect(calls(FULL)).toBe(2));
    await answer(BUST("a"), { counts: { a: { unread: 1, owe_reply: 0 } } });
    await act(async () => { await p; });
    await answer(FULL, { counts: { a: { unread: 0, owe_reply: 0 } } });
    await act(async () => { await new Promise((res) => setTimeout(res, 10)); });
    expect(read.result.current.counts.a).toEqual({ unread: 0, owe_reply: 0 });
    expect(calls(FULL)).toBe(2);
  });

  it("an OnlyFans/Fansly bust cancels the in-flight full read and holds its answer, as on main", async () => {
    const qc = qcOf();
    const read = renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    await answer(FULL, { counts: { a: { unread: 4, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.counts.a).toEqual({ unread: 4, owe_reply: 0 }));
    act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    await waitFor(() => expect(calls(FULL)).toBe(2));
    const r = actions(qc);
    let p!: Promise<void>;
    act(() => { p = r.current.refreshOne("a"); });
    await waitFor(() => expect(calls(BUST("a"))).toBe(1));
    expect(qc.getQueryState(KEY)?.fetchStatus).toBe("idle");
    await answer(BUST("a"), { counts: { a: { unread: 1, owe_reply: 0 } } });
    await act(async () => { await p; });
    await answer(FULL, { counts: { a: { unread: 0, owe_reply: 0 } } });
    await act(async () => { await new Promise((res) => setTimeout(res, 10)); });
    expect(read.result.current.counts.a).toEqual({ unread: 1, owe_reply: 0 });
  });

  it("an answer without full_ai keeps the last known Full AI Creators; a told empty list clears them", async () => {
    const qc = qcOf();
    const h = renderHook(() => ({ read: useRosterCountsRead(), fullAi: useFullAiAccounts() }), { wrapper: wrap(qc) });
    await answer(FULL, { counts: {}, full_ai: ["a"] });
    await waitFor(() => expect([...h.result.current.fullAi]).toEqual(["a"]));
    act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 } } });
    await waitFor(() => expect(h.result.current.read.counts.a?.unread).toBe(1));
    expect([...h.result.current.fullAi]).toEqual(["a"]);
    act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 } }, full_ai: [] });
    await waitFor(() => expect(h.result.current.fullAi.size).toBe(0));
  });

  it("a missing Cell keeps its last known Full AI Creators beside the answering Cells' ids", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    const up = { s03: true };
    vi.spyOn(cellMap, "perCreatorCell").mockImplementation(async (read) => [
      { cell: "s02", control: false, ok: true, value: await read("s02") },
      up.s03
        ? { cell: "s03", control: false, ok: true, value: { counts: {}, full_ai: ["b"] } as never }
        : { cell: "s03", control: false, ok: false, error: new Error("down") },
    ]);
    const qc = qcOf();
    const h = renderHook(() => useFullAiAccounts(), { wrapper: wrap(qc) });
    renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    await answer(FULL, { counts: {}, full_ai: ["a"] });
    await waitFor(() => expect([...h.result.current].sort()).toEqual(["a", "b"]));
    up.s03 = false;
    act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    await answer(FULL, { counts: {}, full_ai: ["c"] });
    await waitFor(() => expect([...h.result.current].sort()).toEqual(["b", "c"]));
  });

  it("marks cached counts unknown when the Cell map refresh fails", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    const readCells = vi.spyOn(cellMap, "perCreatorCell").mockImplementation(async (read) => [
      { cell: "s02", control: false, ok: true, value: await read("s02") },
    ]);
    const qc = qcOf();
    const read = renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    const counts = { a: { unread: 3, owe_reply: 0 } };
    await answer(FULL, { counts });
    await waitFor(() => expect(read.result.current.known("a")).toBe(true));
    readCells.mockRejectedValueOnce(new Error("/auth/cells unavailable"));
    await act(async () => { await qc.invalidateQueries({ queryKey: KEY }); });
    await waitFor(() => expect(read.result.current.known("a")).toBe(false));
    expect(read.result.current.counts).toEqual(counts);
  });

  it("a failed (5xx) Cell keeps its Creators' last known counts, listed missing; recovery brings fresh counts", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    const s03 = { up: true, counts: { b: { unread: 2, owe_reply: 1 } } };
    vi.spyOn(cellMap, "perCreatorCell").mockImplementation(async (read) => [
      { cell: "s02", control: false, ok: true, value: await read("s02") },
      s03.up
        ? { cell: "s03", control: false, ok: true, value: { counts: s03.counts } as never }
        : { cell: "s03", control: false, ok: false, error: new RelayError(503, { detail: "cell down" }) },
    ]);
    const qc = qcOf();
    const read = renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.counts.b).toEqual({ unread: 2, owe_reply: 1 }));
    act(() => dispatchRosterBumps(qc, parseBump({ fan_id: "7", message_id: "1" }, "b", Date.now())!));
    await new Promise((r) => setTimeout(r, 2));

    s03.up = false;
    act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    await answer(FULL, { counts: { a: { unread: 4, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.missing).toEqual(["s03"]));
    expect(read.result.current.counts).toEqual({ a: { unread: 4, owe_reply: 0 }, b: { unread: 2, owe_reply: 1 } });
    expect(read.result.current.known("b")).toBe(true);
    expect(read.result.current.settled).toBe(false);
    expect(pendingCount(qc.getQueryData(ROSTER_BUMPS_KEY), "b"), "a kept count does not settle a later +1").toBe(1);

    s03.up = true;
    s03.counts = { b: { unread: 5, owe_reply: 0 } };
    act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    await answer(FULL, { counts: { a: { unread: 4, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.missing).toEqual([]));
    expect(read.result.current.counts.b).toEqual({ unread: 5, owe_reply: 0 });
    expect(read.result.current.settled).toBe(true);
  });

  it("a failed Cell keeps a refreshed count, not the older full read's, and a later +1 stays on top", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    vi.spyOn(eventBus, "isConnected").mockReturnValue(true);
    const s03 = { up: true };
    vi.spyOn(cellMap, "perCreatorCell").mockImplementation(async (read) => [
      { cell: "s02", control: false, ok: true, value: await read("s02") },
      s03.up
        ? { cell: "s03", control: false, ok: true, value: { counts: { b: { unread: 2, owe_reply: 0 } } } as never }
        : { cell: "s03", control: false, ok: false, error: new RelayError(503, null) },
    ]);
    const qc = qcOf();
    const shown = renderHook(() => useRosterCounts(), { wrapper: wrap(qc) });
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 } } });
    await waitFor(() => expect(shown.result.current.b?.unread).toBe(2));
    await new Promise((r) => setTimeout(r, 2));
    act(() => dispatchRosterBumps(qc, parseBump({ fan_id: "7", message_id: "1" }, "b", Date.now())!));
    await new Promise((r) => setTimeout(r, 2));
    const r = actions(qc);
    let p!: Promise<void>;
    act(() => { p = r.current.refreshOne("b"); });
    await answer(BUST("b"), { counts: { b: { unread: 3, owe_reply: 0 } } });
    await act(async () => { await p; });
    await waitFor(() => expect(pendingCount(qc.getQueryData(ROSTER_BUMPS_KEY), "b")).toBe(0));
    expect(shown.result.current.b.unread).toBe(3);
    await new Promise((r) => setTimeout(r, 2));
    act(() => dispatchRosterBumps(qc, parseBump({ fan_id: "8", message_id: "2" }, "b", Date.now())!));
    await new Promise((r) => setTimeout(r, 2));

    s03.up = false;
    act(() => { void qc.refetchQueries({ queryKey: KEY }); });
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 } } });
    await waitFor(() => expect(qc.getQueryData<Merged<RosterCountsResp>>(KEY)?.missing).toEqual(["s03"]));
    expect(qc.getQueryData<Merged<RosterCountsResp>>(KEY)?.value.counts.b).toEqual({ unread: 3, owe_reply: 0 });
    expect(pendingCount(qc.getQueryData(ROSTER_BUMPS_KEY), "b")).toBe(1);
    expect(shown.result.current.b.unread).toBe(4);
  });

  it("a Cell failed since the first load leaves its Creators unknown, never 0", async () => {
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    vi.spyOn(cellMap, "perCreatorCell").mockImplementation(async (read) => [
      { cell: "s02", control: false, ok: true, value: await read("s02") },
      { cell: "s03", control: false, ok: false, error: new RelayError(502, null) },
    ]);
    const qc = qcOf();
    const read = renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    await answer(FULL, { counts: { a: { unread: 1, owe_reply: 0 } } });
    await waitFor(() => expect(read.result.current.missing).toEqual(["s03"]));
    expect(read.result.current.counts.b).toBeUndefined();
    expect(read.result.current.known("b")).toBe(false);
    expect(read.result.current.known("a")).toBe(true);
  });

  it("a full read started before a bust and answering after it does not overwrite the bust's entry", async () => {
    const qc = qcOf();
    renderHook(() => useRosterCountsRead(), { wrapper: wrap(qc) });
    await waitFor(() => expect(calls(FULL)).toBe(1));
    const r = actions(qc);
    let p!: Promise<void>;
    act(() => { p = r.current.refreshOne("a"); });
    await answer(BUST("a"), { counts: { a: { unread: 3, owe_reply: 0 } } });
    await act(async () => { await p; });
    await answer(FULL, { counts: { a: { unread: 0, owe_reply: 0 }, b: { unread: 1, owe_reply: 0 } } });
    await act(async () => { await new Promise((res) => setTimeout(res, 10)); });
    expect(qc.getQueryData<Merged<RosterCountsResp>>(KEY)?.value.counts.a).toEqual({ unread: 3, owe_reply: 0 });
  });
});

describe("useRosterCountsRead polls every 30 s whatever the stream or the accounts rows say", () => {
  const on = { n: 2, at: 1, v: 3, grey: null };
  const slot = (unread_total: unknown) => ({ freshness: { values: { unread_total } } });
  function mount(answer?: { readonly owner: readonly object[] } | { readonly chatter: readonly object[] }) {
    const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
    principal.chatter = !!answer && "chatter" in answer;
    if (answer && "owner" in answer) {
      qc.setQueryData(ownerAccountsQuery("u1").queryKey, { accounts: answer.owner, active_account_id: null });
    } else if (answer) qc.setQueryData(chatterAccountsQuery.queryKey, answer.chatter);
    const get = vi.spyOn(relay, "get").mockResolvedValue({ counts: {} });
    renderHook(() => useRosterCountsRead(), {
      wrapper: ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children),
    });
    return () => get.mock.calls.filter(([path]) => path === "/admin/accounts/roster-counts").length;
  }
  beforeEach(() => { vi.useFakeTimers(); resetRosterCountsModuleState(); principal.chatter = false; });
  afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

  it.each([
    ["owner: every row has a live slot, stream up", { owner: [{ id: "a1", ...slot(on) }, { id: "a2", ...slot(on) }] }, true],
    ["owner: every row has a live slot, stream down", { owner: [{ id: "a1", ...slot(on) }, { id: "a2", ...slot(on) }] }, false],
    ["owner: a row without the slot", { owner: [{ id: "a1", ...slot(on) }, { id: "a2" }] }, true],
    ["chatter: a split-inbox bound row", { chatter: [{ account_id: "a1", ...slot(on) }] }, true],
    ["no accounts answer cached yet", undefined, true],
  ] as const)("%s: the mount read plus one per 30 s", async (_n, answer, up) => {
    vi.spyOn(eventBus, "isConnected").mockReturnValue(up);
    const reads = mount(answer);
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    expect(ROSTER_POLL_MS).toBe(30_000);
    expect(reads()).toBe(21);
  });
});

describe("NIZ count guard: unchanged polls and routine freshness ticks cause zero renders", () => {
  const wrap = (qc: QueryClient) => function Wrap({ children }: { children: ReactNode }) {
    return createElement(QueryClientProvider, { client: qc }, children);
  };
  beforeEach(() => { resetRosterCountsModuleState(); principal.chatter = false; });
  afterEach(() => vi.restoreAllMocks());

  it("routine creator_refreshed and unchanged roster-counts refetches trigger 0 re-renders", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
    vi.spyOn(eventBus, "isConnected").mockReturnValue(true);
    let serverNow = 1_000_000;
    let unread = 3;
    vi.spyOn(relay, "get").mockImplementation(async () => ({
      counts: { a: { unread, owe_reply: 1 } },
      now: (serverNow += 30_000),
      watch: { a: { state: "open" as const } },
    }));

    let renders = 0;
    const h = renderHook(() => {
      renders += 1;
      return useRosterCounts();
    }, { wrapper: wrap(qc) });

    await waitFor(() => expect(h.result.current.a?.unread).toBe(3));
    act(() => {
      dispatchCreatorFreshness(qc, "u1", {
        type: "refreshed",
        body: { account_id: "a", boot: 1, seq: 1, now: 10_000, at: 9_000, values: { unread_total: { n: 3, at: 9_000, amber: 1 } } },
        receivedAt: 10_000,
      });
    });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    const settled = renders;

    for (let i = 2; i <= 6; i++) {
      act(() => {
        dispatchCreatorFreshness(qc, "u1", {
          type: "refreshed",
          body: { account_id: "a", boot: 1, seq: i, now: i * 10_000, at: i * 10_000, values: { unread_total: { n: 3, at: i * 10_000, amber: 1 } } },
          receivedAt: i * 10_000,
        });
      });
    }
    expect(renders).toBe(settled);

    await act(async () => { await qc.refetchQueries({ queryKey: ["roster-counts", "u1"] }); await new Promise((r) => setTimeout(r, 20)); });
    await act(async () => { await qc.refetchQueries({ queryKey: ["roster-counts", "u1"] }); await new Promise((r) => setTimeout(r, 20)); });
    expect(renders).toBe(settled);

    act(() => {
      dispatchCreatorFreshness(qc, "u1", {
        type: "refreshed",
        body: { account_id: "a", boot: 1, seq: 7, now: 70_000, at: 70_000, values: { unread_total: { n: 4, at: 70_000, amber: 1 } } },
        receivedAt: 70_000,
      });
    });
    expect(h.result.current.a?.unread).toBe(4);
    expect(renders).toBe(settled + 1);

    unread = 5;
    await act(async () => { await qc.refetchQueries({ queryKey: ["roster-counts", "u1"] }); await new Promise((r) => setTimeout(r, 20)); });
    expect(renders).toBeGreaterThan(settled + 1);
  });

  it("a poll that only turns tabs_short on reaches the reader", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
    const tabs = { priority: 12 };
    const get = vi.spyOn(relay, "get").mockResolvedValue({ counts: { a: { unread: 57, owe_reply: 1, tabs } } });
    const h = renderHook(() => useHeldRosterCounts(), { wrapper: wrap(qc) });
    await waitFor(() => expect(h.result.current.counts.a?.tabs).toEqual(tabs));
    get.mockResolvedValue({ counts: { a: { unread: 57, owe_reply: 1, tabs, tabs_short: true } } });
    await act(async () => { await qc.refetchQueries({ queryKey: ["roster-counts", "u1"] }); });
    await waitFor(() => expect(h.result.current.counts.a?.tabs_short).toBe(true));
  });

  it("useFullAiAccounts reads nothing itself but registers a queryFn, and useHeldRosterCounts shares that answer", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
    const get = vi.spyOn(relay, "get").mockResolvedValue({
      counts: { a: { unread: 4, owe_reply: 1 } },
      full_ai: ["a"],
    });
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    const fullAi = renderHook(() => useFullAiAccounts(), { wrapper: wrap(qc) });

    expect(get).not.toHaveBeenCalled();

    const query = qc.getQueryCache().find({ queryKey: ["roster-counts", "u1"], exact: true });
    expect(query?.options.queryFn).toBeTypeOf("function");

    await act(async () => { await query?.fetch(); });
    expect(get).toHaveBeenCalledTimes(1);
    expect(query?.state.error).toBeNull();
    expect(errSpy).not.toHaveBeenCalled();
    await waitFor(() => expect(fullAi.result.current.has("a")).toBe(true));

    const held = renderHook(() => useHeldRosterCounts(), { wrapper: wrap(qc) });
    expect(held.result.current).toEqual({ counts: { a: { unread: 4, owe_reply: 1 } }, pending: false });
    expect(get).toHaveBeenCalledTimes(1);
  });
});

describe("the inlined roster-counts answer of the document", () => {
  const FULL = "/admin/accounts/roster-counts";
  const body = (unread: number) => JSON.stringify({ counts: { a: { unread, owe_reply: 0 } } });
  let fetched: string[];
  const setup = () => {
    const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    return {
      list: () => renderHook(() => useHeldRosterCounts(), { wrapper }).result,
      actions: renderHook(() => useRosterCountActions(), { wrapper }).result,
    };
  };

  beforeEach(() => {
    resetRosterCountsModuleState();
    principal.chatter = false;
    resetInline();
    seedInline({ [inlineKey(FULL)]: Promise.resolve({ status: 200, body: body(3) }) });
    fetched = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      fetched.push(String(url));
      return new Response(body(0), { status: 200, headers: { "content-type": "application/json" } });
    }));
  });
  afterEach(() => { vi.unstubAllGlobals(); resetInline(); });

  it("is not shown by a list opened after a refresh with no roster cached", async () => {
    const { list, actions } = setup();
    await act(() => actions.current.refreshOne("a"));
    const shown = list();
    await waitFor(() => expect(shown.current.pending).toBe(false));
    expect(shown.current.counts.a.unread).toBe(0);
    expect(fetched).toContain(FULL);
  });

  it("still boots a mounted list without a request, a refresh during that read included", async () => {
    const { list, actions } = setup();
    const shown = list();
    await act(() => actions.current.refreshOne("a", { fallbackToAll: false }));
    await waitFor(() => expect(shown.current.counts.a?.unread).toBe(0));
    expect(fetched).toEqual([`${FULL}?bust=a`]);
  });
});
