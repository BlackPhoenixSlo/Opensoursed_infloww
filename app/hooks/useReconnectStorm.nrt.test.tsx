import { act, cleanup, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const eventListeners = new Map<string, Set<(e: Record<string, unknown>) => void>>();
const stateListeners = new Set<(c: boolean) => void>();
const streamListeners = new Set<(c: { connected: boolean; accounts: readonly string[] | null }) => void>();
let connected = true;

vi.mock("@/lib/events", () => ({
  eventBus: {
    isConnected: () => connected,
    isPaused: () => false,
    badgesOnly: () => false,
    inBatch: () => false,
    on(type: string, fn: (e: Record<string, unknown>) => void) {
      let set = eventListeners.get(type);
      if (!set) eventListeners.set(type, (set = new Set()));
      set.add(fn);
      return () => { set?.delete(fn); };
    },
    onStateChange(fn: (c: boolean) => void) {
      stateListeners.add(fn);
      fn(connected);
      return () => stateListeners.delete(fn);
    },
    onStreamState(fn: (c: { connected: boolean; accounts: readonly string[] | null }) => void) {
      streamListeners.add(fn);
      return () => streamListeners.delete(fn);
    },
  },
}));
vi.mock("@/lib/relay", () => ({
  relay: { get: vi.fn(async () => ({ list: [], hasMore: false })) },
  isRateLimited: () => false,
}));

import { pendingCount, type RosterBumps } from "@/hooks/rosterBumps";
import { useAccountStateEvents } from "@/hooks/useAccountStateEvents";
import { useChatMessages } from "@/hooks/useChatMessages";
import { ROSTER_BUMPS_KEY } from "@/hooks/useRosterBumps";

function setUp(up: boolean) {
  connected = up;
  act(() => {
    for (const fn of stateListeners) fn(up);
    for (const fn of streamListeners) fn({ connected: up, accounts: null });
  });
}

describe("reconnect storm calm guard (NRT)", () => {
  let qc: QueryClient;
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client: qc }, children);

  beforeEach(() => {
    vi.useFakeTimers();
    eventListeners.clear();
    stateListeners.clear();
    streamListeners.clear();
    connected = true;
    qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("fires 0 SSE_POLLED / roster-counts invalidations during a 10-drop brief reconnect storm, while still re-arming after a sustained drop", () => {
    const invSpy = vi.spyOn(qc, "invalidateQueries").mockResolvedValue();
    renderHook(() => useAccountStateEvents(), { wrapper });
    invSpy.mockClear();

    for (let i = 0; i < 10; i++) {
      setUp(false);
      act(() => { vi.advanceTimersByTime(3_500); });
      setUp(true);
      act(() => { vi.advanceTimersByTime(500); });
    }
    expect(invSpy).not.toHaveBeenCalled();

    setUp(false);
    act(() => { vi.advanceTimersByTime(6_100); });
    const keys = () => invSpy.mock.calls.map(([f]) => (f as { queryKey?: unknown } | undefined)?.queryKey);
    expect(keys()).toContainEqual(["roster-counts"]);
    expect(keys()).toContainEqual(["scheduled-sends"]);

    invSpy.mockClear();
    setUp(true);
    expect(keys()).toEqual([["roster-counts"]]);
  });

  it("causes 0 open-chat useChatMessages re-renders during a 10-drop brief reconnect storm", () => {
    qc.setQueryData(["messages", "100", 500], []);
    let renders = 0;
    renderHook(() => {
      renders += 1;
      return useChatMessages({ accountId: "100", fanId: 500, enabled: true, prefetchWindowMs: 120_000 });
    }, { wrapper });

    act(() => { vi.advanceTimersByTime(50); });
    const baseline = renders;

    for (let i = 0; i < 10; i++) {
      setUp(false);
      act(() => { vi.advanceTimersByTime(3_500); });
      setUp(true);
      act(() => { vi.advanceTimersByTime(500); });
    }
    expect(renders - baseline).toBe(0);
  });

  it("preserves pending unread roster bumps across a <6 s drop + reconnect, and resets them after a sustained drop", () => {
    const invSpy = vi.spyOn(qc, "invalidateQueries").mockResolvedValue();
    renderHook(() => useAccountStateEvents(), { wrapper });
    invSpy.mockClear();

    act(() => {
      for (const fn of eventListeners.get("chat_bumped") ?? []) {
        fn({ __account_id: "100", chat_bumped: { fan_id: "500", message_id: "m1" } });
      }
    });
    expect(pendingCount(qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY), "100")).toBe(1);

    setUp(false);
    act(() => { vi.advanceTimersByTime(3_500); });
    setUp(true);
    act(() => { vi.advanceTimersByTime(500); });
    expect(pendingCount(qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY), "100")).toBe(1);
    expect(invSpy).not.toHaveBeenCalled();

    setUp(false);
    act(() => { vi.advanceTimersByTime(6_100); });
    expect(pendingCount(qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY), "100")).toBe(0);
  });

  it("applies the initial offline state immediately when switching useChatMessages to an already-offline account", () => {
    qc.setQueryData(["messages", "100", 500], []);
    qc.setQueryData(["messages", "200", 600], []);
    const { rerender } = renderHook(
      ({ accountId, fanId }: { accountId: string; fanId: number }) =>
        useChatMessages({ accountId, fanId, enabled: true, prefetchWindowMs: 120_000 }),
      { wrapper, initialProps: { accountId: "100", fanId: 500 } },
    );

    const refetched = vi.spyOn(qc.getQueryCache().find({ queryKey: ["messages", "200", 600] })!, "fetch");
    connected = false;
    act(() => { rerender({ accountId: "200", fanId: 600 }); });
    act(() => { vi.advanceTimersByTime(31_000); });
    expect(refetched).toHaveBeenCalled();
  });
});
