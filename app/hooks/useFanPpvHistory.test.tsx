import { type ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { relay } from "@/lib/relay";
import { useFanPpvHistory, type PpvHistoryResp } from "./useFanPpvHistory";

const makeResp = (n: number): PpvHistoryResp => ({
  items: Array.from({ length: n }, (_, i) => ({
    transaction_id: i + 1,
    message_id: 100 + i,
    price_cents: 1000,
    net_cents: 800,
    fee_cents: 200,
    vat_cents: 0,
    purchased_at: "2026-12-01T00:00:00Z",
    sent_at: "2026-12-01T00:00:00Z",
    sent_by_employee_id: null,
    employee_name: null,
    employee_color: null,
  })),
  summary: { count: n, max_cents: 1000, avg_cents: 1000, tips_cents: 0, messages_cents: n * 1000, posts_cents: 0, total_cents: n * 1000 },
  currency: "USD",
});

const makeQc = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
const wrap = (qc: QueryClient) => function Wrap({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("useFanPpvHistory without lastSuccess React state mirror", () => {
  it("NDC3 guard: keeps cached smaller-limit rows from React Query across remount when a larger limit fails", async () => {
    const page12 = makeResp(12);
    const getSpy = vi.spyOn(relay, "get").mockImplementation(async (path: string) => {
      if (path.endsWith("limit=12")) return page12;
      throw new Error("ledger down");
    });

    const qc = makeQc();
    const first = renderHook(() => useFanPpvHistory("acct-1", 7, 12), { wrapper: wrap(qc) });
    await waitFor(() => expect(first.result.current.data).toBe(page12));
    first.unmount();

    const second = renderHook(() => useFanPpvHistory("acct-1", 7, 50), { wrapper: wrap(qc) });
    await waitFor(() => expect(second.result.current.isError).toBe(true));
    expect(second.result.current.data).toBe(page12);
    expect(getSpy).toHaveBeenCalledTimes(2);
  });

  it("NDC3 guard: does not trigger an extra render-time setState pass on load and recovers cleanly on reload", async () => {
    const page12 = makeResp(12);
    vi.spyOn(relay, "get").mockResolvedValue(page12);

    const qc1 = makeQc();
    let renders = 0;
    const first = renderHook(() => {
      renders += 1;
      return useFanPpvHistory("acct-1", 7, 12);
    }, { wrapper: wrap(qc1) });
    await waitFor(() => expect(first.result.current.data).toBe(page12));
    expect(renders).toBe(2);
    first.unmount();

    qc1.clear();
    vi.spyOn(relay, "get").mockRejectedValueOnce(new Error("down"));
    const afterClear = renderHook(() => useFanPpvHistory("acct-1", 7, 50), { wrapper: wrap(qc1) });
    await waitFor(() => expect(afterClear.result.current.isError).toBe(true));
    expect(afterClear.result.current.data).toBeUndefined();
    afterClear.unmount();

    const qc2 = makeQc();
    vi.spyOn(relay, "get").mockResolvedValueOnce(page12);
    const reloaded = renderHook(() => useFanPpvHistory("acct-1", 7, 12), { wrapper: wrap(qc2) });
    await waitFor(() => expect(reloaded.result.current.data).toBe(page12));
  });
});
