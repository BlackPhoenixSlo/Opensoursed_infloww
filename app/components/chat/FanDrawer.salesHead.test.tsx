import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const { relayGet, ppv, insights } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  ppv: { items: [] as unknown[] },
  insights: { current: undefined as unknown },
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
vi.mock("@/hooks/useFanInsights", () => ({ useFanInsights: () => ({ data: insights.current }) }));
vi.mock("@/hooks/useFanPpvHistory", () => ({
  useFanPpvHistory: () => ({ data: { items: ppv.items, summary: { max_cents: 1000, avg_cents: 0 }, currency: "USD" }, isLoading: false }),
}));
const SALE = {
  transaction_id: 1, message_id: 501, price_cents: 1000, net_cents: null, fee_cents: null,
  vat_cents: null, purchased_at: "2026-01-02T03:04:05Z", sent_at: null,
  sent_by_employee_id: null, employee_name: null, employee_color: null,
};
const SALE_MEDIA = {
  id: 501, text: "", price: 10, isFree: false, isOpened: true, isFromQueue: false, mediaCount: 1,
  createdAt: "2026-01-02T03:04:05Z",
  media: [{ id: 9, type: "photo", files: { full: { url: "https://cdn.test/full.jpg" }, thumb: { url: "https://cdn.test/thumb.jpg" } } }],
};
vi.mock("@/hooks/useFanChatMedia", () => ({
  useFanChatMedia: (...args: unknown[]) => ({
    data: { pages: (args[2] as { purchased?: boolean })?.purchased ? [{ list: [SALE_MEDIA] }] : [] },
    isLoading: false, fetchNextPage: vi.fn(), hasNextPage: false,
  }),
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
const renderDrawer = () => render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });

beforeEach(() => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  relayGet.mockReset();
  relayGet.mockImplementation(() => Promise.resolve({}));
  ppv.items = [SALE];
  insights.current = { ppv_recent: { count: 6, bought: 5, unbought_streak: 1, buy_rate_pct: 83, highest_cents: 5500, lowest_cents: 700, currency: "USD" } };
});
afterEach(() => { cleanup(); qc.clear(); window.localStorage.clear(); });

describe("FanDrawer Sales head", () => {
  it("Spending behavior shows no PPV chart and no Full history link", async () => {
    renderDrawer();
    const block = await screen.findByRole("region", { name: "Spending behavior" });
    expect(within(block).queryByRole("group", { name: "PPV timeline" })).toBeNull();
    expect(within(block).queryByText("PPV timeline")).toBeNull();
    expect(screen.queryByRole("button", { name: "Full history ↗" })).toBeNull();
  });

  it("the Sales head reads PPV timeline with See chart, which opens the Spending habits modal that Close and Esc close", async () => {
    const user = userEvent.setup();
    renderDrawer();
    await user.click(await screen.findByRole("tab", { name: "Sales" }));
    const pane = screen.getByRole("dialog", { name: "Fan insights" });

    expect(within(pane).getByRole("heading", { level: 2 }).textContent).toBe("PPV timeline");
    expect(within(pane).queryByRole("heading", { name: "Sales" })).toBeNull();
    const see = within(pane).getByRole("button", { name: "See chart" });
    expect(see.getAttribute("aria-haspopup")).toBe("dialog");
    expect(screen.queryByRole("group", { name: "PPV timeline" })).toBeNull();

    await user.click(see);
    const modal = screen.getByRole("dialog", { name: "Spending habits" });
    expect(pane.contains(modal)).toBe(false);
    expect(within(pane).queryByRole("group", { name: "PPV timeline" })).toBeNull();
    const chart = within(modal).getByRole("group", { name: "PPV timeline" });
    expect(within(chart).getByRole("button", { name: "Preview the $10.00 PPV" })).toBeTruthy();
    expect(within(modal).getByRole("list", { name: "Legend" }).textContent).toBe("BoughtLocked");

    await user.click(within(modal).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", { name: "Spending habits" })).toBeNull();

    await user.click(see);
    expect(screen.getByRole("dialog", { name: "Spending habits" })).toBeTruthy();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Spending habits" })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Fan insights" })).toBeTruthy();
  });

  it("the Sales head title never truncates beside See chart", async () => {
    const user = userEvent.setup();
    renderDrawer();
    await user.click(await screen.findByRole("tab", { name: "Sales" }));
    const pane = screen.getByRole("dialog", { name: "Fan insights" });
    const title = within(pane).getByRole("heading", { level: 2 });
    expect(title.className.split(" ")).not.toContain("truncate");
    expect(title.className.split(" ")).not.toContain("min-w-0");
    expect(title.className.split(" ")).toContain("whitespace-nowrap");
    const see = within(pane).getByRole("button", { name: "See chart" }).className.split(" ");
    expect(see).toContain("shrink-0");
    expect(see).not.toContain("px-[15px]");
  });

  it("Sales shows one Buy rate line and Highest / Lowest price tiles, without Unbought streak", async () => {
    const user = userEvent.setup();
    renderDrawer();
    await user.click(await screen.findByRole("tab", { name: "Sales" }));
    const panel = screen.getByRole("tabpanel");

    expect(within(panel).getByText(/^Buy rate:/).textContent).toBe("Buy rate: 5/6 (83%)");
    expect(within(panel).getByTitle("5 of 6 manual PPVs bought")).toBeTruthy();
    const terms = within(panel).getAllByRole("term").map((t) => [t.textContent, t.nextElementSibling?.textContent]);
    expect(terms).toEqual([["Highest price", "$55"], ["Lowest price", "$7"]]);
    expect(within(panel).queryByText(/Unbought streak/)).toBeNull();
  });

  it("with nothing sent, Buy rate and both tiles read —", async () => {
    insights.current = undefined;
    const user = userEvent.setup();
    renderDrawer();
    await user.click(await screen.findByRole("tab", { name: "Sales" }));
    const panel = screen.getByRole("tabpanel");

    expect(within(panel).getByText(/^Buy rate:/).textContent).toBe("Buy rate: —");
    const terms = within(panel).getAllByRole("term").map((t) => [t.textContent, t.nextElementSibling?.textContent]);
    expect(terms).toEqual([["Highest price", "—"], ["Lowest price", "—"]]);
  });
});
