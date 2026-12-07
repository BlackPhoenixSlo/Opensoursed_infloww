import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, renderHook, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { AccountMeta, OFChatItem } from "@/lib/relay";
import { ofUserFullKey } from "@/hooks/useOFUser";
import { useFanActivity } from "@/hooks/useLastPurchases";

const { relayGet, ppv } = vi.hoisted(() => ({ relayGet: vi.fn(), ppv: { currency: undefined as string | undefined } }));
vi.mock("@/lib/relay", async (orig) => ({
  SALARY_FREQUENCIES: (await orig<typeof import("@/lib/relay")>()).SALARY_FREQUENCIES,
  relay: { get: relayGet, post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  proxyImage: (u: string) => u,
  proxyScrubFrame: (u: string) => u,
}));

const ACCOUNTS: AccountMeta[] = [
  { id: "of-1", nickname: "Olive", is_active: true, proxy_down: false },
  { id: "fl-1", nickname: "Fern", platform: "fansly", is_active: true, proxy_down: false },
];
const LOADED = { isSuccess: true, isPending: false, isLoading: false, isError: false, data: { accounts: ACCOUNTS, active_account_id: null } };
const DISABLED = { isSuccess: false, isPending: true, isLoading: false, isError: false, fetchStatus: "idle", data: undefined };
let accountsQ: object = LOADED;
vi.mock("@/hooks/useAccounts", () => ({
  useAccountLabel: (id?: string | null) => id ?? "",
  useAccounts: () => accountsQ,
}));
let nickname: string | null = null;
vi.mock("@/hooks/useFan", () => ({
  useFan: () => ({ data: { id: 7, tags: [], custom_nickname: nickname, notes: null }, isLoading: false, update: { mutate: vi.fn(), isPending: false } }),
}));
vi.mock("@/hooks/useMassExclude", () => ({
  useMassExclude: () => ({ isOn: false, isLoading: false, toggle: vi.fn() }),
}));
vi.mock("@/hooks/useFanPpvHistory", () => ({
  useFanPpvHistory: () => ({ data: { items: [], summary: { max_cents: 0, avg_cents: 0 }, currency: ppv.currency }, isLoading: false }),
}));
vi.mock("@/hooks/useFanChatMedia", () => ({
  useFanChatMedia: () => ({ data: { pages: [] }, isLoading: false, fetchNextPage: vi.fn(), hasNextPage: false }),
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
  accountsQ = LOADED;
  nickname = null;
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
  expect(screen.getByText(expected)).toBeTruthy();
});

describe("FanDrawer example placeholders follow the Creator's currency", () => {
  it.each([["EUR", "€"], ["USD", "$"]])("%s", async (currency, sign) => {
    ppv.currency = currency;
    const { container } = render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await screen.findByText("Fan Seven");
    const placeholders = [...container.querySelectorAll("[placeholder]")].map((e) => e.getAttribute("placeholder"));
    expect(placeholders).toContain(`loves bondage, German, paid ${sign}500 last week…`);
    expect(placeholders).toContain(`${sign}4k / month`);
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
    await screen.findByText("Fan Seven");

    expect(transactionReads()).toEqual([]);
  });

  it("avoids a second spend lookup when the fan activity feed has no purchase", async () => {
    render(<FanDrawer open onClose={vi.fn()} accountId="fl-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
    await screen.findByText("Fan Seven");
    expect(relayGet.mock.calls.map(([path]) => path)).not.toContain("/admin/fans/fl-1/spend-batch?ids=7");
  });

  it("keeps fan activity unsettled when the roster fails without data", () => {
    accountsQ = { ...DISABLED, isPending: false, isError: true };
    const { result } = renderHook(() => useFanActivity(["of-1"]), { wrapper: Wrap });
    expect(result.current.loaded).toBe(false);
    expect(transactionReads()).toEqual([]);
  });
});
