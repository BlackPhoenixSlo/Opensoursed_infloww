import { afterEach, describe, expect, it, vi } from "vitest";
import { createElement, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";

const readMoneyList = vi.fn();
vi.mock("@/lib/moneyLists", () => ({ readMoneyList: (...a: unknown[]) => readMoneyList(...a) }));
vi.mock("@/hooks/useOfReadGate", () => ({ useOfReadGate: () => () => "on" }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
const relayGet = vi.hoisted(() => vi.fn(async (..._a: unknown[]) => ({})));
vi.mock("@/lib/relay", () => ({ relay: { get: relayGet } }));

import { eventBus } from "@/lib/events";
import { SEEN_KEY } from "@/lib/moneyRailStorage";
import { MONEY_ROWS_CAP } from "@/lib/notifText";
import { SEEN_WRITE_THROTTLE_MS, useMoneyRailFeed } from "./useMoneyRailFeed";

const SETTINGS = { smallRows: 1, bigRows: 6, accounts: null, surfaces: null };
const ACCOUNTS = Array.from({ length: 20 }, (_, i) => ({ id: `a${i}`, platform: "onlyfans" as const }));

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("useMoneyRailFeed storage", () => {
  it("keeps list results in memory: no money-rail snapshot reads or writes as 40 queries resolve one by one", async () => {
    let n = 0;
    readMoneyList.mockImplementation(async (aid: string, type: string) => {
      await new Promise((r) => setTimeout(r, n++ * 25));
      return [{ id: `${aid}-${type}`, type, text: "tipped $5", createdAt: new Date().toISOString(), user: { id: 1 } }];
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const sets = vi.spyOn(Storage.prototype, "setItem");
    const gets = vi.spyOn(Storage.prototype, "getItem");

    const { result } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS, open: false }),
      { wrapper },
    );
    await waitFor(() => expect(readMoneyList).toHaveBeenCalledTimes(40));
    await waitFor(() => expect(result.current.merged).toHaveLength(Math.min(40, MONEY_ROWS_CAP)), { timeout: 3_000 });

    const touched = [...sets.mock.calls, ...gets.mock.calls].map(([k]) => k).filter((k) => String(k).includes("snapshot"));
    expect(touched).toEqual([]);
    expect(qc.getQueryCache().findAll({ queryKey: ["notif-list"] }).every((q) => (q.options as { refetchOnWindowFocus?: unknown }).refetchOnWindowFocus === false)).toBe(true);
  });

  it("throttles money-rail seenTs localStorage writes across bursts and flushes on pagehide", async () => {
    vi.useFakeTimers();
    const base = Date.UTC(2026, 11, 13, 12, 0, 0);
    vi.setSystemTime(base);
    window.localStorage.setItem(SEEN_KEY, JSON.stringify(base - 10_000));
    let step = 0;
    readMoneyList.mockImplementation(async (aid: string, type: string) => [
      { id: `${aid}-${type}-${step}`, type, text: "tipped $5", createdAt: new Date(base + step * 1_000).toISOString(), user: { id: 1 } },
    ]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const sets = vi.spyOn(Storage.prototype, "setItem");

    const { unmount } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS.slice(0, 1), open: false }),
      { wrapper },
    );
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    const seenWrites = () => sets.mock.calls.filter(([k]) => k === SEEN_KEY).length;
    expect(seenWrites()).toBe(1);

    for (let i = 1; i <= 5; i++) {
      step = i;
      vi.advanceTimersByTime(1_000);
      await act(async () => { await qc.refetchQueries({ queryKey: ["notif-list"] }); });
    }
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(seenWrites()).toBe(1);

    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    expect(seenWrites()).toBe(1);

    act(() => { window.dispatchEvent(new Event("pagehide")); });
    expect(seenWrites()).toBe(2);
    expect(JSON.parse(window.localStorage.getItem(SEEN_KEY)!)).toBe(base + 5_000);

    step = 6;
    vi.advanceTimersByTime(SEEN_WRITE_THROTTLE_MS + 100);
    await act(async () => { await qc.refetchQueries({ queryKey: ["notif-list"] }); });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(seenWrites()).toBe(3);
    unmount();
  });
});

describe("useMoneyRailFeed chat detail", () => {
  const row = { __accountId: "a0", withUser: { id: 1 }, lastMessage: { id: 9, text: "hi", createdAt: new Date().toISOString(), fromUser: { id: 1 } } };
  async function detailRead(rowAgeMs: number) {
    relayGet.mockClear();
    readMoneyList.mockImplementation(async (aid: string, type: string) =>
      [{ id: `${aid}-${type}`, type, text: "tipped $5", createdAt: new Date().toISOString(), user: { id: 1 } }]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["chats", "a0"], { pages: [{ rows: [row] }] }, { updatedAt: Date.now() - rowAgeMs });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const { result } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS.slice(0, 1), open: false }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.merged.length).toBeGreaterThan(0));
    await waitFor(() => expect(qc.getQueryCache().findAll({ queryKey: ["money-rail-attrib"] }).length).toBeGreaterThan(0));
    await new Promise((r) => setTimeout(r, 20));
    return relayGet.mock.calls.some(([p]) => p === "/api/of/v2/chats/1");
  }

  it("a fresh cached chat row stands in for the detail read", async () => {
    expect(await detailRead(0)).toBe(false);
  });

  it("a chat row restored from an old session still gets the live detail read", async () => {
    expect(await detailRead(3 * 60 * 60_000)).toBe(true);
  });

  it("with SSE connected, a visible rail still re-reads OF's feed after 10 minutes for rows SSE missed", async () => {
    vi.useFakeTimers();
    vi.spyOn(eventBus, "isConnected").mockReturnValue(true);
    readMoneyList.mockImplementation(async (aid: string, type: string) => [
      { id: `${aid}-${type}`, type, text: "tipped $5", createdAt: "2026-11-20T12:00:00Z", user: { id: 1 } },
    ]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const { result, unmount } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS.slice(0, 1), open: false }),
      { wrapper },
    );
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(result.current.merged).toHaveLength(2);
    const reads = readMoneyList.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(10 * 60_000); });
    expect(readMoneyList.mock.calls.length).toBeGreaterThan(reads);
    unmount();
  });

  it("unchanged refetches keep merged ref-stable", async () => {
    readMoneyList.mockImplementation(async (aid: string, type: string) => [
      { id: `${aid}-${type}`, type, text: "tipped $5", createdAt: "2026-11-20T12:00:00Z", user: { id: 1 } },
    ]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);

    const { result, unmount } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS.slice(0, 4), open: false }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.merged).toHaveLength(8));

    const beforeMerged = result.current.merged;
    await act(async () => { await qc.refetchQueries({ queryKey: ["notif-list"] }); });
    expect(result.current.merged).toBe(beforeMerged);
    unmount();
  });
});
