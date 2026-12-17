import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const { relayGet, ppv } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  ppv: { summary: {} as Record<string, unknown> },
}));
vi.mock("@/lib/relay", async (orig) => ({
  SALARY_FREQUENCIES: (await orig<typeof import("@/lib/relay")>()).SALARY_FREQUENCIES,
  relay: { get: relayGet, post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  proxyImage: (u: string) => u,
  proxyScrubFrame: (u: string) => u,
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccountLabel: (id?: string | null) => id ?? "",
  useAccounts: () => ({ isSuccess: true, isPending: false, isLoading: false, isError: false, data: { accounts: [], active_account_id: null } }),
}));
vi.mock("@/hooks/useFan", () => ({
  useFan: () => ({ data: { id: 7, tags: [], custom_nickname: null, notes: null }, isLoading: false, update: { mutate: vi.fn(), isPending: false } }),
}));
vi.mock("@/hooks/useMassExclude", () => ({
  useMassExclude: () => ({ isOn: false, isLoading: false, toggle: vi.fn() }),
}));
vi.mock("@/hooks/useFanInsights", () => ({ useFanInsights: () => ({ data: undefined }) }));
vi.mock("@/hooks/useFanPpvHistory", () => ({
  useFanPpvHistory: () => ({ data: { items: [], summary: ppv.summary, currency: "USD" }, isLoading: false }),
}));
vi.mock("@/hooks/useFanChatMedia", () => ({
  useFanChatMedia: () => ({ data: { pages: [] }, isLoading: false, fetchNextPage: vi.fn(), hasNextPage: false }),
}));
vi.mock("./PersonaClaims", () => ({ PersonaClaims: () => null }));

import { FanDrawer } from "./FanDrawer";

const CHAT = {
  withUser: { id: 7, name: "Fan Seven", username: "fan7", avatar: null, displayName: "", notice: "" },
} as never;

let qc: QueryClient;
function Wrap({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}
const renderDrawer = (sub?: Record<string, unknown>) => {
  qc.setQueryData(["of-user", "of-1", 7, "full"], { id: 7, displayName: "Old Nick", ...(sub ? { subscribedOnData: sub } : {}) });
  return render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
};
const values = (block: HTMLElement) => within(block).getAllByRole("definition").map((d) => d.textContent);

beforeEach(() => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  relayGet.mockReset();
  relayGet.mockImplementation(() => Promise.resolve({}));
  ppv.summary = {};
});
afterEach(() => { cleanup(); qc.clear(); window.localStorage.clear(); });

describe("FanDrawer insights copy", () => {
  it("Spending behavior names no fan beside its title", async () => {
    renderDrawer();
    const block = await screen.findByRole("region", { name: "Spending behavior" });
    const head = within(block).getByRole("heading", { level: 3 }).parentElement!;
    expect(within(head).queryByText("Old Nick")).toBeNull();
    expect(within(head).queryByTitle("Old Nick")).toBeNull();
  });

  it("Total spend and PPV Total keep cents, Tip Total reads $0 with no tips, and empty Avgs read - Avg", async () => {
    ppv.summary = {
      count: 5, avg_cents: 2893, messages_cents: 14467, tips_cents: 0, tips_count: 0, max_cents: 5500,
      highest: { kind: "ppv_message", cents: 5500, at: "2026-12-14T12:00:00Z" },
    };
    renderDrawer({ totalSumm: 144.67, messagesSumm: 144.67, tipsSumm: 0 });
    let block = await screen.findByRole("region", { name: "Spending behavior" });
    let defs = within(block).getAllByRole("definition");
    expect(defs[0].textContent).toBe("$144.67");
    expect(defs[2].textContent).toMatch(/^\$144\.67 Total/);
    expect(defs[3].textContent).toMatch(/^\$0 Total/);
    expect(within(defs[2]).getByText(/Avg$/).textContent).toBe("$28.93 Avg");
    expect(within(defs[3]).getByText(/Avg$/).textContent).toBe("- Avg");
    expect(defs[4].textContent).toBe("$55PPV | Dec 14, 2026");
    cleanup();
    qc.clear();

    ppv.summary = {};
    renderDrawer();
    block = await screen.findByRole("region", { name: "Spending behavior" });
    defs = within(block).getAllByRole("definition");
    expect(within(defs[2]).getByText(/Avg$/).textContent).toBe("- Avg");
    expect(within(defs[3]).getByText(/Avg$/).textContent).toBe("- Avg");
  });

  it("Subscription reads Infloww's Status, Cost, Duration and Auto-renewal", async () => {
    const cases: [Record<string, unknown>, string[]][] = [
      [{ status: "active", price: 5.3, duration: "1 day" }, ["Active", "$5.30/month", "1 day", "On"]],
      [{ status: "active", price: 9.99, duration: "3 months" }, ["Active", "$9.99/month", "3 months", "On"]],
      [{ status: "active", price: 9.9, duration: "1 month" }, ["Active", "$9.90/month", "1 month", "On"]],
      [{ status: "active", price: 5, duration: "1 month" }, ["Active", "$5/month", "1 month", "On"]],
      [{ status: null, price: 0, duration: "1 month", expiredAt: "2026-07-16T12:00:00Z" }, ["Expired: Jul 16, 2026", "free", "1 month", "Off"]],
    ];
    for (const [sub, want] of cases) {
      renderDrawer(sub);
      expect(values(await screen.findByRole("region", { name: "Subscription" }))).toEqual(want);
      cleanup();
      qc.clear();
    }
  });
});
