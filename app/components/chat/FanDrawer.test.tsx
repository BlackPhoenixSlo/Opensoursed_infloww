import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { AccountMeta, OFChatItem } from "@/lib/relay";
import { ofUserFullKey } from "@/hooks/useOFUser";
import { useFanActivity } from "@/hooks/useLastPurchases";

const { relayGet, ppv, chatMediaMock } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  ppv: { currency: undefined as string | undefined, items: [] as unknown[] },
  chatMediaMock: vi.fn(),
}));
vi.mock("@/lib/relay", async (orig) => ({
  SALARY_FREQUENCIES: (await orig<typeof import("@/lib/relay")>()).SALARY_FREQUENCIES,
  relay: { get: relayGet, post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  proxyImage: (u: string) => u,
  proxyScrubFrame: (u: string) => u,
}));

const ACCOUNTS: AccountMeta[] = [
  { id: "of-1", nickname: "Olive", is_active: true, proxy_down: false },
  { id: "fl-1", nickname: "Fern", platform: "fansly", is_active: true, proxy_down: false },
  { id: "fv-1", nickname: "Vera", platform: "fanvue", is_active: true, proxy_down: false },
];
const LOADED = { isSuccess: true, isPending: false, isLoading: false, isError: false, data: { accounts: ACCOUNTS, active_account_id: null } };
const DISABLED = { isSuccess: false, isPending: true, isLoading: false, isError: false, fetchStatus: "idle", data: undefined };
let accountsQ: object = LOADED;
vi.mock("@/hooks/useAccounts", () => ({
  useAccountLabel: (id?: string | null) => id ?? "",
  useAccounts: () => accountsQ,
}));
let fanSpendCents = 0;
let fanUsername: string | null = null;
let nickname: string | null = null;
vi.mock("@/hooks/useFan", () => ({
  useFan: () => ({ data: { id: 7, tags: [], custom_nickname: nickname, notes: null, lifetime_spend_cents: fanSpendCents, of_username: fanUsername }, isLoading: false, update: { mutate: vi.fn(), isPending: false } }),
}));
vi.mock("@/hooks/useMassExclude", () => ({
  useMassExclude: () => ({ isOn: false, isLoading: false, toggle: vi.fn() }),
}));
let ppvSummary: Record<string, number> = { max_cents: 0, avg_cents: 0 };
vi.mock("@/hooks/useFanPpvHistory", () => ({
  useFanPpvHistory: () => ({ data: { items: ppv.items, summary: ppvSummary, currency: ppv.currency }, isLoading: false }),
}));
vi.mock("@/hooks/useFanChatMedia", () => ({
  useFanChatMedia: (...args: unknown[]) => chatMediaMock(...args),
}));
vi.mock("./PersonaClaims", () => ({ PersonaClaims: () => null }));

import { FanDrawer } from "./FanDrawer";

const CHAT = {
  withUser: { id: 7, name: "Fan Seven", username: "fan7", avatar: null, displayName: "", notice: "" },
} as never;

const transactionReads = () => relayGet.mock.calls
  .filter(([path]) => String(path).startsWith("/api/of/v2/payouts/transactions"))
  .map(([, ctx]) => (ctx as { accountId?: string } | undefined)?.accountId);

let qc: QueryClient;
function Wrap({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  accountsQ = LOADED;
  fanSpendCents = 0;
  fanUsername = null;
  ppvSummary = { max_cents: 0, avg_cents: 0 };
  nickname = null;
  ppv.items = [];
  window.localStorage.setItem("chatterly:fan-insights-blocks:v3", JSON.stringify({ order: [], hidden: [], seen: ["fan"] }));
  chatMediaMock.mockReset();
  chatMediaMock.mockImplementation(() => ({ data: { pages: [] }, isLoading: false, fetchNextPage: vi.fn(), hasNextPage: false }));
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  relayGet.mockReset();
  relayGet.mockImplementation((path: string) => Promise.resolve(
    path.startsWith("/api/of/v2/payouts/transactions") ? { list: [], hasMore: false } : {},
  ));
});
afterEach(() => { cleanup(); qc.clear(); window.localStorage.clear(); ppv.currency = undefined; });

it.each([
  ["row label before the live profile resolves", undefined, "CRM nickname", "Row label"],
  ["live label", "Live label", "CRM nickname", "Live label"],
  ["cleared label with a CRM nickname", "", "CRM nickname", "CRM nickname"],
  ["cleared label with no CRM nickname", "", null, "Fan Seven"],
])("%s", (_label, live, stored, expected) => {
  nickname = stored;
  const chat = { withUser: { id: 7, name: "Fan Seven", displayName: "Row label" } } as OFChatItem;
  if (live !== undefined) qc.setQueryData(ofUserFullKey("of-1", 7), { id: 7, displayName: live });
  render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={chat} />, { wrapper: Wrap });
  expect(screen.getAllByText(expected)[0]).toBeTruthy();
});

describe("FanDrawer example placeholders follow the Creator's currency", () => {
  it.each([["EUR", "€"], ["USD", "$"]])("%s", async (currency, sign) => {
    ppv.currency = currency;
    const { container } = render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await screen.findAllByText("Fan Seven");
    const placeholders = [...container.querySelectorAll("[placeholder]")].map((e) => e.getAttribute("placeholder"));
    expect(placeholders).toContain(`loves bondage, German, paid ${sign}500 last week…`);
    expect(screen.getByRole("textbox", { name: "Salary" }).closest("dd")!.textContent!.startsWith(sign)).toBe(true);
  });
});

describe("FanDrawer fan activity in a mixed OnlyFans + Fansly scope", () => {
  it.each([
    ["loaded", LOADED],
    ["failed with cached accounts", { ...LOADED, isSuccess: false, isError: true }],
  ])("reads transactions only for the OnlyFans Creator when the roster is %s", async (_label, state) => {
    accountsQ = state;
    render(<FanDrawer open onClose={vi.fn()} accountId="fl-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await screen.findAllByText("Fan Seven");

    await waitFor(() => expect(transactionReads()).toContain("of-1"));
    expect(transactionReads()).toEqual(["of-1"]);
  });

  it("skips transactions when the roster query is disabled", async () => {
    accountsQ = DISABLED;
    render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await screen.findAllByText("Fan Seven");

    expect(transactionReads()).toEqual([]);
  });

  it("avoids a second spend lookup when the fan activity feed has no purchase", async () => {
    render(<FanDrawer open onClose={vi.fn()} accountId="fl-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await screen.findAllByText("Fan Seven");
    expect(relayGet.mock.calls.map(([path]) => path)).not.toContain("/admin/fans/fl-1/spend-batch?ids=7");
  });

  it("keeps fan activity unsettled when the roster fails without data", () => {
    accountsQ = { ...DISABLED, isPending: false, isError: true };
    const { result } = renderHook(() => useFanActivity(["of-1"]), { wrapper: Wrap });
    expect(result.current.loaded).toBe(false);
    expect(transactionReads()).toEqual([]);
  });
});

describe("FanDrawer fan activity on a Creator whose Platform lacks it", () => {
  beforeEach(() => {
    ppv.currency = "USD";
    qc.setQueryData(["chatter", "self", "accounts"], ACCOUNTS.map((a) => ({ account_id: a.id, platform: a.platform ?? "onlyfans" })));
  });

  it.each([["fl-1"]])("%s: no transactions read", async (id) => {
    render(<FanDrawer open onClose={vi.fn()} accountId={id} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await screen.findByText("Total spend");
    expect(transactionReads()).toEqual([]);
  });

  it.each([["of-1"], ["fv-1"]])("%s keeps the Last spend cell and reads transactions", async (id) => {
    render(<FanDrawer open onClose={vi.fn()} accountId={id} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    expect(await screen.findByText("Last spend")).toBeInTheDocument();
    await waitFor(() => expect(transactionReads()).toEqual([id]));
  });
  const totalSpend = async () => (await screen.findByText("Total spend")).nextElementSibling?.textContent;
  it.each([
    ["fv-1", 0, "—"], ["fl-1", 0, "$0"], ["of-1", 0, "$0"],
    ["fv-1", 1500, "$15"], ["of-1", 1500, "$15"],
  ])("%s with %i banked cents: Total spend reads %s", async (id, cents, shown) => {
    fanSpendCents = cents;
    render(<FanDrawer open onClose={vi.fn()} accountId={id} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await waitFor(async () => expect(await totalSpend()).toBe(shown));
  });  it.each([
    ["fv-1", 2000, "$20"], ["fv-1", null, "—"], ["fv-1", 0, "—"],
  ])("%s: insights total %s over a stale $0 fan record reads %s", async (id, total, shown) => {
    relayGet.mockImplementation((path: string) => Promise.resolve(
      path === `/admin/fans/${id}/7/insights` ? { total_spend_cents: total } : {},
    ));
    render(<FanDrawer open onClose={vi.fn()} accountId={id} fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => p === `/admin/fans/${id}/7/insights`)).toBe(true));
    await waitFor(async () => expect(await totalSpend()).toBe(shown));
  });
  const lastSpend = async () => (await screen.findByText("Last spend")).nextElementSibling?.textContent;
  const feedSale = { id: "o-1", amount: 20, net: 16, createdAt: "2026-11-05T18:00:00Z", description: "Message from Fan Seven", status: "done", user: { id: 7 } };
  it("fv-1: a sale only in payouts/transactions stays out of Total and Last spend, matching the empty ledger rows", async () => {
    relayGet.mockImplementation((path: string) => Promise.resolve(
      path.startsWith("/api/of/v2/payouts/transactions") ? { list: [feedSale], hasMore: false }
        : path === "/admin/fans/fv-1/7/insights" ? { total_spend_cents: null }
          : path.startsWith("/admin/fans/fv-1/spend-batch") ? { spend: {} } : {},
    ));
    render(<FanDrawer open onClose={vi.fn()} accountId="fv-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await waitFor(() => expect(transactionReads()).toEqual(["fv-1"]));
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => p === "/admin/fans/fv-1/spend-batch?ids=7")).toBe(true));
    expect(await totalSpend()).toBe("—");
    expect(await lastSpend()).toBe("—");
  });
  it("fv-1: a banked ledger sale fills Total, Last spend and PPV from the ledger", async () => {
    ppvSummary = { max_cents: 300, avg_cents: 300, messages_cents: 300, tips_cents: 0 };
    const at = new Date(Date.now() - 2 * 3600_000).toISOString();
    relayGet.mockImplementation((path: string) => Promise.resolve(
      path.startsWith("/api/of/v2/payouts/transactions") ? { list: [], hasMore: false }
        : path === "/admin/fans/fv-1/7/insights" ? { total_spend_cents: 300 }
          : path.startsWith("/admin/fans/fv-1/spend-batch") ? { spend: { 7: { spend_cents: 300, last_purchase_at: at } } } : {},
    ));
    render(<FanDrawer open onClose={vi.fn()} accountId="fv-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await waitFor(async () => expect(await totalSpend()).toBe("$3"));
    await waitFor(async () => expect(await lastSpend()).not.toBe("—"));
    expect(screen.getByText("PPV").nextElementSibling?.textContent).toMatch(/^\$3 Total/);
  });
  it("of-1: Last spend reads the PPV ledger summary and never asks spend-batch", async () => {
    ppvSummary = { max_cents: 2000, avg_cents: 2000, last: { kind: "message", cents: 2000, at: new Date().toISOString() } } as never;
    relayGet.mockImplementation((path: string) => Promise.resolve(
      path.startsWith("/api/of/v2/payouts/transactions") ? { list: [{ ...feedSale, createdAt: new Date().toISOString() }], hasMore: false } : {},
    ));
    render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await waitFor(async () => expect(await totalSpend()).toBe("$20"));
    await waitFor(async () => expect(await lastSpend()).not.toBe("—"));
    expect(relayGet.mock.calls.some(([p]) => String(p).includes("spend-batch"))).toBe(false);
  });
});

describe("FanDrawer handle line", () => {
  beforeEach(() => {
    window.localStorage.setItem("chatterly:fan-insights-blocks:v3", JSON.stringify({ order: [], hidden: [], seen: ["fan"] }));
    qc.setQueryData(["chatter", "self", "accounts"], ACCOUNTS.map((a) => ({ account_id: a.id, platform: a.platform ?? "onlyfans" })));
  });
  const BARE = { withUser: { id: 7, name: "Fan Seven", avatar: null, displayName: "", notice: "" } } as never;
  const handleOf = async () => {
    await screen.findByText("fv-1");
    return screen.queryByText(/^@/)?.textContent ?? null;
  };
  it("never shows Fanvue's numeric alias as an id; OnlyFans keeps it", async () => {
    const { unmount } = render(<FanDrawer open onClose={vi.fn()} accountId="fv-1" fanId={7} chat={BARE} />, { wrapper: Wrap });
    await screen.findByText("fv-1");
    expect(screen.queryByText("id 7", { exact: false })).toBeNull();
    unmount();
    render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={BARE} />, { wrapper: Wrap });
    await screen.findByText("id 7", { exact: false });
  });
  it("hides the line instead of showing the numeric id when no source has a handle", async () => {
    render(<FanDrawer open onClose={vi.fn()} accountId="fv-1" fanId={7} chat={BARE} />, { wrapper: Wrap });
    expect(await handleOf()).toBeNull();
  });
  it("takes the chat list row's handle when the drawer's chat has none", async () => {
    qc.setQueryData(["chats", "fv-1"], { pages: [{ rows: [{ withUser: { id: 7, username: "quartz_pilot" }, __accountId: "fv-1" }], hasMore: false }], pageParams: [0] });
    render(<FanDrawer open onClose={vi.fn()} accountId="fv-1" fanId={7} chat={BARE} />, { wrapper: Wrap });
    expect(await handleOf()).toBe("@quartz_pilot");
  });
  it("falls back to the fan record's handle", async () => {
    fanUsername = "stored_handle";
    render(<FanDrawer open onClose={vi.fn()} accountId="fv-1" fanId={7} chat={BARE} />, { wrapper: Wrap });
    expect(await handleOf()).toBe("@stored_handle");
  });
});

describe("FanDrawer chat_media OF diet", () => {
  it("pinned: defers purchased=1 chat_media until Sales tab and requests 50 items without auto-paging past page 1", async () => {
    const fetchNextPage = vi.fn();
    ppv.items = [{ transaction_id: 1, message_id: 10, price_cents: 1000, purchased_at: "2026-12-01T00:00:00Z" }];
    chatMediaMock.mockImplementation(() => ({
      data: { pages: [{ list: [], hasMore: true }] },
      isLoading: false,
      isFetching: false,
      isError: false,
      fetchNextPage,
      hasNextPage: true,
    }));

    render(<FanDrawer open pinned onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await screen.findAllByText("Fan Seven");

    const calls = () => chatMediaMock.mock.calls.map(([, , opts]) => opts as { purchased?: boolean; limit?: number; enabled?: boolean });
    expect(calls().some((o) => o.purchased === true && o.enabled === true)).toBe(false);
    expect(calls().some((o) => o.purchased === false && o.limit === 50 && o.enabled === true)).toBe(true);
    expect(fetchNextPage).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("tab", { name: "Sales" }));
    await waitFor(() => expect(calls().some((o) => o.purchased === true && o.enabled === true)).toBe(true));
  });

  it("slide-over (no hover to warm it): reads purchased=1 at open, never while deferred or for a fan who bought nothing", async () => {
    chatMediaMock.mockImplementation(() => ({ data: { pages: [] }, isFetching: false, isError: false, hasNextPage: false }));
    const boughtRead = () => chatMediaMock.mock.calls.some(([, , o]) => {
      const opts = o as { purchased?: boolean; enabled?: boolean };
      return opts.purchased === true && opts.enabled === true;
    });
    const drawer = (defer: boolean) => <FanDrawer open defer={defer} onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />;
    chatMediaMock.mockClear();
    ppv.items = [];
    const none = render(drawer(false), { wrapper: Wrap });
    await screen.findAllByText("Fan Seven");
    expect(boughtRead()).toBe(false);
    none.unmount();
    ppv.items = [{ transaction_id: 1, message_id: 10, price_cents: 1000, purchased_at: "2026-12-01T00:00:00Z" }];
    const { rerender } = render(drawer(true), { wrapper: Wrap });
    await screen.findAllByText("Fan Seven");
    expect(boughtRead()).toBe(false);
    rerender(drawer(false));
    expect(boughtRead()).toBe(true);
  });
});

describe("FanDrawer split inbox tag", () => {
  it("shows Split inbox row in Fan extras when the Creator is split and hides it when unsplit", async () => {
    window.localStorage.setItem("chatterly:fan-insights-blocks:v3", JSON.stringify({ order: [], hidden: [], seen: ["fanExtras"] }));
    let groupCount = 2;
    relayGet.mockImplementation((path: string) => {
      if (path.startsWith("/admin/split-inbox")) {
        return Promise.resolve({
          account_id: "of-1",
          config: { group_count: groupCount, assignments: groupCount > 1 ? { 7: 2 } : {} },
        });
      }
      return Promise.resolve(path.startsWith("/api/of/v2/payouts/transactions") ? { list: [], hasMore: false } : {});
    });

    const first = render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    expect(await screen.findByText("Split inbox")).toBeInTheDocument();
    expect(screen.getByText("Inbox 2").closest("[data-inbox-group]")).toHaveAttribute("data-inbox-group", "2");
    first.unmount();

    groupCount = 1;
    qc.clear();
    render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await screen.findByText("Nickname");
    expect(screen.queryByText("Split inbox")).toBeNull();
    expect(screen.queryByText(/^Inbox \d+$/)).toBeNull();
  });
});

describe("FanDrawer slide-over vs pinned focus and scroll lock", () => {
  it("slide-over locks body scroll and consumes Escape; pinned desktop pane does neither", () => {
    const onClose = vi.fn();
    const slide = render(<FanDrawer open onClose={onClose} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    const dialog = screen.getByRole("dialog", { name: "Fan insights" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(document.body.style.overflowY).toBe("hidden");
    expect(dialog).toHaveFocus();
    const notPrevented = fireEvent.keyDown(document, { key: "Escape" });
    expect(notPrevented).toBe(false);
    expect(onClose).toHaveBeenCalledTimes(1);
    slide.unmount();
    expect(document.body.style.overflowY).toBe("");

    const onClosePinned = vi.fn();
    const pinned = render(<FanDrawer open pinned onClose={onClosePinned} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    expect(screen.queryByRole("dialog", { name: "Fan insights" })).toBeNull();
    expect(document.body.style.overflowY).toBe("");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClosePinned).not.toHaveBeenCalled();
    pinned.unmount();
  });
});
