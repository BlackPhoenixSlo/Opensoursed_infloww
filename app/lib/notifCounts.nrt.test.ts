import { createElement, type ReactNode } from "react";
import { act, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { eventBus } from "@/lib/events";
import { installFrameNotify } from "@/lib/frameNotify";
import { applyCountEvent, countKey, markListRowsRead, writeCounts, type NotifCounts } from "@/lib/notifCounts";
import { creatorFreshnessKey, dispatchCreatorFreshness, readCreatorFreshness, useFreshnessSelect } from "@/hooks/useCreatorFreshness";
import type { Freshness } from "@/lib/creatorFreshness";
import { useQuery } from "@tanstack/react-query";

const snap = (id: string, seq: number, unread: number): Freshness => ({
  account_id: id,
  boot: 1,
  seq,
  now: 1_000 * seq,
  at: 1_000 * seq,
  cycle_s: 60,
  live: "up",
  live_since: 0,
  values: { unread_total: { n: unread, at: 1_000 * seq } },
});

describe("notifCounts & creatorFreshness burst coalescing (NRT)", () => {
  let qc: QueryClient;

  afterEach(() => {
    qc?.clear();
  });

  it("a 30-event burst still paints once", async () => {
    vi.useFakeTimers();
    const uninstall = installFrameNotify();
    qc = new QueryClient();
    qc.setQueryData(countKey("acc-1"), { all: 5, tip: 2 });
    let renders = 0;
    const { result, unmount } = renderHook(() => {
      renders += 1;
      return useQuery<NotifCounts>({ queryKey: countKey("acc-1"), enabled: false }).data;
    }, { wrapper: ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children) });
    renders = 0;
    act(() => eventBus.runBatch(() => {
      for (let i = 0; i < 30; i++) applyCountEvent(qc, "acc-1", { kind: "arrived", key: "tip" });
    }));
    await act(async () => { await vi.advanceTimersByTimeAsync(16); });
    expect(result.current).toEqual({ all: 35, tip: 32 });
    expect(renders).toBe(1);
    unmount();
    uninstall();
    vi.useRealTimers();
  });

  it("an SSE batch writes counts and read rows straight to the one cached copy, skipping no-ops", () => {
    qc = new QueryClient();
    qc.setQueryData(countKey("acc-1"), { all: 5, tip: 2, purchases: 3 });
    qc.setQueryData(["notif-list", "acc-1", "purchases"], [{ id: "2", type: "purchases", isRead: true }]);
    qc.setQueryData(["notif-list", "acc-1", "tip"], [
      { id: "10", type: "tip", isRead: false },
      { id: "11", type: "tip", isRead: false },
    ]);
    const counts = () => qc.getQueryData<NotifCounts>(countKey("acc-1"));
    const tips = () => qc.getQueryData<Array<{ isRead: boolean }>>(["notif-list", "acc-1", "tip"])?.map((r) => r.isRead);
    let updates = 0;
    const unsub = qc.getQueryCache().subscribe((ev) => { if (ev.type === "updated") updates += 1; });

    eventBus.runBatch(() => {
      writeCounts(qc, "acc-1", { all: 34, tip: 31, purchases: 3 });
      expect(counts()).toEqual({ all: 34, tip: 31, purchases: 3 });
      applyCountEvent(qc, "acc-1", { kind: "arrived", key: "tip" });
      expect(counts()).toEqual({ all: 35, tip: 32, purchases: 3 });
      markListRowsRead(qc, "acc-1", { id: "10" });
      expect(tips()).toEqual([true, false]);
      markListRowsRead(qc, "acc-1", { tab: "all" });
      expect(tips()).toEqual([true, true]);
      updates = 0;
      writeCounts(qc, "acc-1", { all: 35, tip: 32, purchases: 3 });
      markListRowsRead(qc, "acc-1", { tab: "all" });
    });
    expect(updates).toBe(0);
    unsub();
  });

  it("a creator_refreshed burst writes the one cached copy at once and paints once", async () => {
    vi.useFakeTimers();
    const uninstall = installFrameNotify();
    qc = new QueryClient();
    let renders = 0;
    const { result, unmount } = renderHook(() => {
      renders += 1;
      return useFreshnessSelect((s) => s?.["acc-1"]?.values.unread_total?.n ?? null, { server: null });
    }, { wrapper: ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children) });
    renders = 0;
    const key = creatorFreshnessKey("anon");
    act(() => eventBus.runBatch(() => {
      for (let i = 1; i <= 20; i++) {
        dispatchCreatorFreshness(qc, "anon", { type: "refreshed", body: snap("acc-1", i, i), receivedAt: i * 10 });
        expect(readCreatorFreshness(qc, "anon")?.["acc-1"]?.seq).toBe(i);
        expect(qc.getQueryData<Record<string, Freshness>>(key)?.["acc-1"]?.seq).toBe(i);
      }
    }));
    await act(async () => { await vi.advanceTimersByTimeAsync(16); });
    expect(result.current).toBe(20);
    expect(renders).toBe(1);
    unmount();
    uninstall();
    vi.useRealTimers();
  });
});
