import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import { FanslyManagerPage } from "@/components/fansly-manager/FanslyManagerPage";
import { findNavLink } from "@/lib/nav";
import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({
  useFlags: () => flags,
  useFlag: (f?: keyof FeatureFlags) => (f ? flags?.[f] : true),
}));
let granted: Set<string> | null = null;
vi.mock("@/components/shell/useGrantedPages", async (orig) => ({
  ...(await orig<typeof import("@/components/shell/useGrantedPages")>()),
  useGrantedPages: () => granted,
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: ACCOUNTS } }),
  useActiveAccounts: () => ACCOUNTS,
}));
const ACCOUNTS = [{ id: "fy-1", nickname: "Fixture Fansly", platform: "fansly", has_session: true }];

const fan = (id: string, name: string, subscribeAt: string | null, active: boolean) => ({
  id, name, username: name.toLowerCase().replace(/ /g, ""), avatar: null,
  subscribedBy: active, subscribedOnData: { subscribeAt, expiredAt: null }, subscribePrice: 9.99,
});
let counts: () => Response;
let subs: () => Response;
let revenue: () => Response;

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  flags = { ...NO_FLAGS, fansly_manager: true };
  granted = null;
  counts = () => jsonRes({ subscribers: { active: 3, expired: 2, all: 5 } });
  subs = () => jsonRes({
    list: [
      fan("f2", "Fixture New", "2026-12-18T10:00:00+00:00", true),
      fan("f3", "Fixture Undated", null, true),
      fan("f1", "Fixture Old", "2026-11-01T10:00:00+00:00", false),
    ],
    hasMore: false,
  });
  revenue = () => jsonRes({ rows: [{ kind: "tip", total_cents: 1500, count: 2 }, { kind: "ppv", total_cents: 1000, count: 1 }] });
  fetchMock = vi.fn(async (url: string) => {
    if (url === "/api/of/v2/subscriptions/count/all") return counts();
    if (url.startsWith("/api/of/v2/subscribers?")) return subs();
    if (url.startsWith("/admin/stats/revenue?")) return revenue();
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const header = (call: unknown[], name: string) => new Headers((call[1] as RequestInit | undefined)?.headers).get(name);
const open = (href = "/fansly-manager/creator") => renderWithProviders(<FanslyManagerPage link={findNavLink(href)!} />);
const callTo = (prefix: string) => fetchMock.mock.calls.find(([u]) => String(u).startsWith(prefix))!;

describe("Fansly Creator Dashboard", () => {
  it("shows the live active, expired and all subscriber counts for the creator", async () => {
    open();
    const card = await screen.findByTestId("fansly-creator-counts");
    for (const [label, n] of [["Active", "3"], ["Expired", "2"], ["All", "5"]]) {
      expect(within(card).getByText(label).nextElementSibling).toHaveTextContent(n);
    }
    expect(header(callTo("/api/of/v2/subscriptions/count/all"), "X-Account-Id")).toBe("fy-1");
  });

  it("hides the counts when the read fails", async () => {
    counts = () => jsonRes({ detail: "boom" }, 500);
    open();
    expect(await screen.findByText("Fixture New")).toBeInTheDocument();
    await screen.findByTestId("fansly-creator-revenue");
    expect(screen.queryByTestId("fansly-creator-counts")).not.toBeInTheDocument();
  });

  it("lists subscribers in the relay's newest-first order with handle, date and status", async () => {
    open();
    const list = await screen.findByRole("list", { name: "Newest subscribers" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((r) => r.querySelector("[data-name]")?.textContent)).toEqual(["Fixture New", "Fixture Undated", "Fixture Old"]);
    expect(within(rows[0]).getByText("@fixturenew")).toBeInTheDocument();
    expect(within(rows[0]).getByRole("time")).toHaveAttribute("dateTime", "2026-12-18T10:00:00+00:00");
    expect(within(rows[0]).getByText("Active")).toBeInTheDocument();
    expect(within(rows[1]).queryByRole("time")).not.toBeInTheDocument();
    expect(within(rows[2]).getByText("Expired")).toBeInTheDocument();
    const read = callTo("/api/of/v2/subscribers?");
    expect(String(read[0])).toBe("/api/of/v2/subscribers?type=all&limit=50&offset=0");
    expect(header(read, "X-Account-Id")).toBe("fy-1");
  });

  it("without the Collections page grant the subscriber rows are hidden and never read", async () => {
    granted = new Set(["/fansly-manager/creator"]);
    open();
    await screen.findByTestId("fansly-creator-revenue");
    await screen.findByTestId("fansly-creator-counts");
    expect(screen.queryByText("Newest subscribers")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).startsWith("/api/of/v2/subscribers"))).toBe(false);
  });

  it("says when there are no subscribers, and retries a failed read", async () => {
    subs = () => jsonRes({ list: [], hasMore: false });
    open();
    expect(await screen.findByText("No subscribers yet")).toBeInTheDocument();
    cleanup();
    subs = () => jsonRes({ detail: "boom" }, 500);
    open();
    expect(await screen.findByText("Could not load subscribers.")).toBeInTheDocument();
    subs = () => jsonRes({ list: [fan("f2", "Fixture New", "2026-12-18T10:00:00+00:00", true)], hasMore: false });
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Fixture New")).toBeInTheDocument();
  });

  it("an empty page with more to come is not called empty", async () => {
    subs = () => jsonRes({ list: [], hasMore: true });
    open();
    expect(await screen.findByText("—")).toBeInTheDocument();
    expect(screen.queryByText("No subscribers yet")).not.toBeInTheDocument();
  });

  it("revenue is our ledger's total, the same figure and window as Earning Statistics", async () => {
    open();
    const total = (await screen.findByTestId("fansly-creator-revenue")).textContent;
    expect(total).toBe("$25");
    expect(screen.getByText("3 purchases")).toBeInTheDocument();
    const mine = new URLSearchParams(String(callTo("/admin/stats/revenue?")[0]).split("?")[1]);
    cleanup();
    fetchMock.mockClear();
    open("/fansly-manager/earning-statistics");
    expect((await screen.findByTestId("fansly-earnings-total")).textContent).toBe(total);
    const theirs = new URLSearchParams(String(callTo("/admin/stats/revenue?")[0]).split("?")[1]);
    expect(Object.fromEntries(mine)).toEqual(Object.fromEntries(theirs));
    expect(mine.get("account_id")).toBe("fy-1");
  });

  it("hides the revenue figure when the ledger read fails", async () => {
    revenue = () => jsonRes({ detail: "boom" }, 500);
    open();
    expect(await screen.findByText("Could not load earnings.")).toBeInTheDocument();
    expect(screen.queryByTestId("fansly-creator-revenue")).not.toBeInTheDocument();
  });
});
