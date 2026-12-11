import { describe, expect, it, vi, type Mock } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(async () => ({ list: [], hasMore: false })) } }));
vi.mock("@/hooks/useAccounts", () => ({ useAccounts: () => ({ data: { accounts: [{ id: "acct-a" }] } }) }));
vi.mock("@/lib/platform", () => ({ accountCan: () => true }));

import { useFanActivity } from "@/hooks/useLastPurchases";
import { relay } from "@/lib/relay";

describe("useFanActivity", () => {
  it("reads payouts on the background lane", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useFanActivity(["acct-a"]), { wrapper });
    await waitFor(() => expect(result.current.loaded).toBe(true));
    const get = relay.get as unknown as Mock;
    expect(get).toHaveBeenCalledWith(
      "/api/of/v2/payouts/transactions?limit=50&offset=0", { accountId: "acct-a", priority: "background" },
    );
  });
});
