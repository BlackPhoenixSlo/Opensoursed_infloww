import { afterEach, describe, expect, it, vi } from "vitest";
import { createElement, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";

const readMoneyList = vi.fn();
vi.mock("@/lib/moneyLists", () => ({ readMoneyList: (...a: unknown[]) => readMoneyList(...a) }));
vi.mock("@/hooks/useOfReadGate", () => ({ useOfReadGate: () => () => "on" }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(async () => ({})) } }));

import { MONEY_ROWS_CAP } from "@/lib/notifText";
import { useMoneyRailFeed } from "./useMoneyRailFeed";

const SETTINGS = { smallRows: 1, bigRows: 6, accounts: null, surfaces: null };
const ACCOUNTS = Array.from({ length: 20 }, (_, i) => ({ id: `a${i}`, platform: "onlyfans" as const }));

afterEach(() => {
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
});
