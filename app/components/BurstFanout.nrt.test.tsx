import { act, cleanup, render, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const relayGet = vi.hoisted(() => vi.fn(async (..._a: unknown[]) => ({ list: [], hasMore: false, by_msg_id: {} })));
vi.mock("@/lib/relay", () => ({ relay: { get: relayGet }, prefetchScreenBundle: vi.fn(async () => null) }));
vi.mock("@/lib/moneyLists", () => ({ readMoneyList: vi.fn(async () => []) }));
vi.mock("@/hooks/useOfReadGate", () => ({ useOfReadGate: () => () => "on" }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
vi.mock("@/hooks/useInboxRealtime", () => ({ useInboxRealtime: () => {} }));
vi.mock("@/hooks/useAccessChangeNotices", () => ({ useAccessChangeNotices: () => {} }));
vi.mock("./useNotificationDelta", () => ({ useNotificationDelta: () => {} }));
vi.mock("@/contexts/UserContext", () => ({ useOptionalUser: () => null }));
vi.mock("@/contexts/ChatterContext", () => ({ useOptionalChatter: () => null }));
vi.mock("@/lib/events", () => ({
  eventBus: { isConnected: () => true, onStateChange: () => () => {}, inBatch: () => false },
}));

import { appendNotifHistory, clearNotifHistory } from "@/lib/notifSettings";
import type { OFChatItem } from "@/lib/relay";
import { dismissToast, pushToast } from "./toastStore";
import { NotificationToaster } from "./NotificationToaster";
import { useMoneyRailFeed } from "./useMoneyRailFeed";
import { useFanSpend, useFanSpendBatch } from "@/hooks/useFanSpend";
import { useUnreadMessagesPrefetch } from "@/hooks/useUnreadMessagesPrefetch";

const SETTINGS = { smallRows: 2, bigRows: 6, accounts: null, surfaces: null };
const ACCOUNTS = [
  { id: "a0", platform: "onlyfans" as const },
  { id: "a1", platform: "onlyfans" as const },
];

const unreadRow = (id: number): OFChatItem => ({
  __accountId: "a0",
  withUser: { id, name: `Fan ${id}` },
  lastMessage: { id: id * 100, text: `hi ${id}`, createdAt: "2026-12-16T10:00:00.000Z" },
  hasUnread: true,
  unreadMessagesCount: 1,
} as OFChatItem);

describe("burst fan-out calming (NRT)", () => {
  let qc: QueryClient;

  beforeEach(() => {
    vi.useFakeTimers();
    relayGet.mockClear();
    qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    clearNotifHistory();
  });

  afterEach(() => {
    cleanup();
    qc.clear();
    clearNotifHistory();
    for (let i = 0; i < 30; i++) {
      dismissToast("a0", `t-${i}`);
      dismissToast("a1", `t-${i}`);
    }
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("ToastStack incurs 0 observer churn when rotating toasts across the same Creators", async () => {
    render(
      <QueryClientProvider client={qc}>
        <NotificationToaster />
      </QueryClientProvider>,
    );

    const makeToast = (aid: string, id: string) => ({
      id,
      accountId: aid,
      typeKey: "tip" as const,
      rawType: "tip",
      user: { id: 10, name: "Fan" },
      text: "Tipped $10",
      createdAt: Date.now(),
      bubble: false,
      href: null,
      expiresAt: Date.now() + 8_000,
    });

    await act(async () => {
      pushToast(makeToast("a0", "t-0"));
      pushToast(makeToast("a1", "t-1"));
      await vi.advanceTimersByTimeAsync(1);
    });

    let observerChurn = 0;
    const unsub = qc.getQueryCache().subscribe((ev) => {
      if (ev.type === "observerAdded" || ev.type === "observerRemoved") observerChurn += 1;
    });

    for (let i = 2; i < 20; i++) {
      await act(async () => {
        pushToast(makeToast(i % 2 === 0 ? "a0" : "a1", `t-${i}`));
        await vi.advanceTimersByTimeAsync(20);
      });
    }
    unsub();
    expect(observerChurn).toBe(0);
  });

  it("MoneyRail settles detailTargets after a rapid sale burst instead of fetching every transient wave", async () => {
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client: qc }, children);
    const { result } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS, open: false }),
      { wrapper },
    );
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    relayGet.mockClear();

    const base = Date.now();
    for (let wave = 0; wave < 8; wave++) {
      await act(async () => {
        for (let k = 0; k < 3; k++) {
          const fid = 1000 + wave * 10 + k;
          appendNotifHistory({
            id: `sale-${fid}`,
            accountId: "a0",
            type: "tip",
            typeKey: "tip",
            user: { id: fid, name: `Payer ${fid}` },
            text: "Tipped $20",
            createdAt: new Date(base + wave * 100 + k).toISOString(),
          });
        }
        await vi.advanceTimersByTimeAsync(80);
      });
    }

    expect(result.current.merged.length).toBeGreaterThanOrEqual(24);
    const midBurstAttrib = relayGet.mock.calls.filter(([p]) => String(p).includes("/attribution")).length;
    expect(midBurstAttrib).toBeLessThanOrEqual(5);

    await act(async () => { await vi.advanceTimersByTimeAsync(350); });
    const afterSettleAttrib = relayGet.mock.calls.filter(([p]) => String(p).includes("/attribution")).length;
    expect(afterSettleAttrib).toBeLessThanOrEqual(10);
  });

  it("useUnreadMessagesPrefetch defers rapid burst waves and warms the settled top-3", async () => {
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client: qc }, children);
    const h = renderHook(
      (p: { rows: OFChatItem[] }) => useUnreadMessagesPrefetch(p.rows, true, [3]),
      { wrapper, initialProps: { rows: [unreadRow(1), unreadRow(2), unreadRow(3)] } },
    );
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });

    for (let wave = 1; wave <= 6; wave++) {
      const b = wave * 10;
      h.rerender({ rows: [unreadRow(b + 1), unreadRow(b + 2), unreadRow(b + 3), unreadRow(1)] });
      await act(async () => { await vi.advanceTimersByTimeAsync(80); });
    }

    const midBurstSeeds = relayGet.mock.calls.filter(([p]) => String(p).startsWith("/admin/messages/")).length;
    expect(midBurstSeeds).toBeLessThanOrEqual(6);

    await act(async () => { await vi.advanceTimersByTimeAsync(350); });
    const seedPaths = relayGet.mock.calls.map(([p]) => String(p)).filter((p) => p.startsWith("/admin/messages/"));
    expect(seedPaths.some((p) => p.includes("/61"))).toBe(true);
    expect(seedPaths.some((p) => p.includes("/62"))).toBe(true);
    expect(seedPaths.some((p) => p.includes("/63"))).toBe(true);
    expect(seedPaths.length).toBeLessThanOrEqual(9);
  });

  it("useFanSpendBatch reports a deferred newcomer's account as not loaded until its batch commits", async () => {
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client: qc }, children);
    const other = { ...unreadRow(2), __accountId: "a1" } as OFChatItem;
    const base = [unreadRow(1), other];
    const h = renderHook((p: { rows: OFChatItem[] }) => useFanSpendBatch(p.rows, { staleTime: 60_000 }), {
      wrapper,
      initialProps: { rows: base },
    });
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(h.result.current.settled).toBe(true);

    h.rerender({ rows: [unreadRow(900), ...base] });
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(h.result.current.settled).toBe(true);

    h.rerender({ rows: [unreadRow(901), unreadRow(900), ...base] });
    expect(h.result.current.settled).toBe(false);
    expect(h.result.current.loaded).toBe(false);

    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(relayGet.mock.calls.some(([p]) => String(p).includes("ids=901"))).toBe(true);
    expect(h.result.current.settled).toBe(true);
  });

  it("caps sustained burst deferral at 1000 ms for MoneyRail detailTargets, useFanSpend, and useUnreadMessagesPrefetch", async () => {
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client: qc }, children);

    renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS, open: false }),
      { wrapper },
    );
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    relayGet.mockClear();

    const base = Date.now();
    for (let wave = 0; wave < 14; wave++) {
      await act(async () => {
        const fid = 3000 + wave;
        appendNotifHistory({
          id: `sustained-${fid}`,
          accountId: "a0",
          type: "tip",
          typeKey: "tip",
          user: { id: fid, name: `Payer ${fid}` },
          text: "Tipped $20",
          createdAt: new Date(base + wave * 100).toISOString(),
        });
        await vi.advanceTimersByTimeAsync(100);
      });
    }
    const attribPaths = relayGet.mock.calls.map(([p]) => String(p)).filter((p) => p.includes("/attribution"));
    expect(attribPaths.some((p) => p.includes("/3009") || p.includes("/3010"))).toBe(true);
    expect(attribPaths.length).toBeLessThanOrEqual(8);

    relayGet.mockClear();
    const initialRows = [unreadRow(1), unreadRow(2)];
    const spend = renderHook((p: { rows: OFChatItem[] }) => useFanSpend(p.rows), {
      wrapper,
      initialProps: { rows: initialRows },
    });
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    relayGet.mockClear();

    const rows = [...initialRows];
    for (let wave = 0; wave < 14; wave++) {
      rows.unshift(unreadRow(500 + wave));
      spend.rerender({ rows: [...rows] });
      await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    }
    const spendCalls = relayGet.mock.calls.map(([p]) => String(p)).filter((p) => p.includes("/spend-batch"));
    expect(spendCalls.some((p) => p.includes("509") || p.includes("510") || p.includes("511"))).toBe(true);

    relayGet.mockClear();
    const warm = renderHook(
      (p: { rows: OFChatItem[] }) => useUnreadMessagesPrefetch(p.rows, true, [3]),
      { wrapper, initialProps: { rows: [unreadRow(7001), unreadRow(7002), unreadRow(7003)] } },
    );
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    for (let wave = 1; wave <= 20; wave++) {
      const b = 7000 + wave * 10;
      warm.rerender({ rows: [unreadRow(b + 1), unreadRow(b + 2), unreadRow(b + 3), unreadRow(7001)] });
      await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    }
    const warmSeeds = relayGet.mock.calls.map(([p]) => String(p)).filter((p) => p.startsWith("/admin/messages/"));
    expect(warmSeeds.some((p) => p.includes("/711") || p.includes("/712") || p.includes("/713"))).toBe(true);
    expect(warmSeeds.length).toBeLessThanOrEqual(15);
  });
});
