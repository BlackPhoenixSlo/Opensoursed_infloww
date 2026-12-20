import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn() } };
});
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [{ id: "7", nickname: "Mia" }] }));
vi.mock("@/lib/appliedSettings", () => ({ useWeekStart: () => "monday" }));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
vi.mock("@/components/stats/chart", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/components/stats/chart")>();
  return { ...mod, LineChart: vi.fn(() => null) };
});

import { LineChart } from "@/components/stats/chart";
import FanReportsCard, { growthSeries } from "@/components/stats/FanReportsCard";
import { relay } from "@/lib/relay";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const FROM = "2026-03-01T00:00:00Z";
const TO = "2026-03-07T23:59:59Z";
const WINDOW = "from=2026-03-01T00%3A00%3A00Z&to=2026-03-07T23%3A59%3A59Z";

const BODY = {
  top_fans: [{
    account_id: "7", fan_id: 1, fan_name: "Whale", username: "whale1", total_cents: 650000, net_or_80_cents: 520000,
    tips_cents: 50000, ppv_cents: 500000, subs_cents: 100000, subscribed_at: null, currency: "USD",
  }],
  traffic: [
    { account_id: "7", kind: "trial", of_id: 71, name: "Reddit trial", source: "Reddit", fans: 1, total_cents: 1500 },
    { account_id: "7", kind: null, of_id: null, name: null, source: null, fans: 3, total_cents: 900 },
  ],
  growth: [{ day: "2026-03-05", new_fans: 2, renewed_fans: 1 }],
};

function renderCard(accountId: string, body: unknown = BODY) {
  const get = relay.get as unknown as Mock;
  get.mockResolvedValue(body);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <FanReportsCard from={FROM} to={TO} fromDay="2026-03-01" toDay="2026-03-07" accountId={accountId} timeZone="UTC" />
    </QueryClientProvider>,
  );
  return get;
}

const pick = (select: string, option: string) => {
  fireEvent.click(screen.getByRole("combobox", { name: select }));
  fireEvent.click(screen.getByRole("option", { name: option }));
};

describe("FanReportsCard", () => {
  it("reads the Creator from its props and renders the cards in Infloww's order", async () => {
    const get = renderCard("7");
    expect(await screen.findByText("Whale")).toBeTruthy();
    expect(get.mock.calls[0][0]).toBe(`/admin/stats/fan-report?${WINDOW}&account_id=7&sort=total`);
    const cards = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(cards.map((c) => c?.replace(/UTC.*$/, "").trim())).toEqual(
      ["New fans (growth & trends)", "Traffic earnings", "Top fans"]);
    expect(screen.queryByRole("columnheader", { name: "Creator" })).toBeNull();
    expect(screen.getByRole("combobox", { name: "Earnings" })).toHaveTextContent("Net earnings");
    pick("Earnings", "Gross earnings");
    // The $6,500 total holds a $5 pending tip: the relay counts uncleared sales.
    expect(screen.getByText("$6,500")).toBeTruthy();
    expect(screen.getByText("Reddit trial")).toBeTruthy();
    expect(screen.getByText("No link")).toBeTruthy();
  });

  it("one non-USD Creator's spend reads in its currency; other currencies sit under Top fans, never added in", async () => {
    renderCard("7", { ...BODY, currency: "EUR", top_fans: BODY.top_fans.map((f) => ({ ...f, currency: "EUR" })) });
    expect(await screen.findByText("€5,200.00")).toBeTruthy();
    pick("Earnings", "Gross earnings");
    expect(screen.getByText("€6,500.00")).toBeTruthy();
    expect(screen.getByText("€15.00")).toBeTruthy();
    cleanup();
    renderCard("7", { ...BODY, subtotals: [{ currency: "USD", cents: 652400 }, { currency: "EUR", cents: 261 }] });
    const top = await screen.findByRole("region", { name: "Top fans" });
    await within(top).findByText("$5,200");
    expect(within(top).getByTitle(/Other currencies/)).toHaveTextContent("€2.61");
  });

  it("ranks and downloads with the same query", async () => {
    const get = renderCard("7");
    await screen.findByText("Whale");
    pick("Rank by", "Rank by tips");
    await waitFor(() => expect(get.mock.calls.at(-1)?.[0]).toBe(`/admin/stats/fan-report?${WINDOW}&account_id=7&sort=tips`));

    const hrefs: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      hrefs.push(this.getAttribute("href") ?? "");
    });
    fireEvent.click(screen.getByRole("button", { name: "Download report" }));
    expect(hrefs).toEqual([`/admin/stats/fan-report?${WINDOW}&account_id=7&sort=tips&format=csv`]);
    click.mockRestore();
  });

  it("ranks the loaded fans by subscription length, oldest first and unknown last, keeping the last server sort", async () => {
    const fan = BODY.top_fans[0];
    const get = renderCard("7", { ...BODY, top_fans: [
      { ...fan, fan_id: 1, fan_name: "Unknown", subscribed_at: null },
      { ...fan, fan_id: 2, fan_name: "Recent", subscribed_at: "2026-03-01T00:00:00Z" },
      { ...fan, fan_id: 3, fan_name: "Oldest", subscribed_at: "2025-01-01T00:00:00Z" },
    ] });
    await screen.findByText("Unknown");
    const names = () => within(screen.getByRole("region", { name: "Top fans" })).getAllByRole("row").slice(1)
      .map((r) => r.querySelector("td div")?.textContent);
    expect(names()).toEqual(["Unknown", "Recent", "Oldest"]);
    pick("Rank by", "Rank by subscription length");
    expect(names()).toEqual(["Oldest", "Recent", "Unknown"]);
    expect(get.mock.calls.every(([u]) => String(u).endsWith("&sort=total"))).toBe(true);
    pick("Rank by", "Rank by tips");
    await waitFor(() => expect(get.mock.calls.at(-1)?.[0]).toMatch(/&sort=tips$/));
    const reads = get.mock.calls.length;
    pick("Rank by", "Rank by subscription length");
    expect(names()).toEqual(["Oldest", "Recent", "Unknown"]);
    expect(get.mock.calls.slice(reads).every(([u]) => String(u).endsWith("&sort=tips"))).toBe(true);
    const hrefs: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      hrefs.push(this.getAttribute("href") ?? "");
    });
    fireEvent.click(screen.getByRole("button", { name: "Download report" }));
    expect(hrefs).toEqual([`/admin/stats/fan-report?${WINDOW}&account_id=7&sort=tips&format=csv`]);
    click.mockRestore();
  });

  it("switches Total spend to net under Net earnings, labels the per-kind columns gross, and Traffic shows no net", async () => {
    renderCard("7");
    await screen.findByText("Whale");
    const heads = () => screen.getAllByRole("columnheader").map((h) => h.textContent);
    pick("Earnings", "Gross earnings");
    expect(screen.getByTestId("total-spend").textContent).toBe("$6,500");
    expect(heads()).not.toContain("Net");
    expect(heads()).toEqual(expect.arrayContaining(["Tips", "PPV sales", "Subscriptions"]));
    pick("Earnings", "Net earnings");
    expect(screen.getByTestId("total-spend").textContent).toBe("$5,200");
    expect(heads()).toEqual(expect.arrayContaining(["Tips (gross)", "PPV sales (gross)", "Subscriptions (gross)"]));
    expect(screen.getByRole("columnheader", { name: "Tips (gross)" })).toHaveAttribute("title",
      expect.stringContaining("Gross"));
    const traffic = within(screen.getByRole("region", { name: "Traffic earnings" }));
    expect(traffic.getAllByText("-")).toHaveLength(2);
    expect(traffic.queryByText("$15")).toBeNull();
  });

  it("draws New fans as All, Renews and New subscribers over the window's days", async () => {
    renderCard("7");
    await screen.findByText("Whale");
    const props = (LineChart as unknown as Mock).mock.calls.at(-1)?.[0];
    expect(props.labels).toEqual(["Mar 1", "Mar 2", "Mar 3", "Mar 4", "Mar 5", "Mar 6", "Mar 7"]);
    expect(props.lines.map((l: { name: string; values: number[] }) => [l.name, l.values])).toEqual([
      ["All", [0, 0, 0, 0, 3, 0, 0]],
      ["Renews", [0, 0, 0, 0, 1, 0, 0]],
      ["New subscribers", [0, 0, 0, 0, 2, 0, 0]],
    ]);
  });

  it("omits the unwired Total fans card", async () => {
    renderCard("7");
    await screen.findByText("Whale");
    expect(screen.queryByRole("region", { name: "Total fans (growth & trends)" })).toBeNull();
  });

  it("shows the error art with Retry when the read fails", async () => {
    const get = relay.get as unknown as Mock;
    get.mockRejectedValue(new Error("boom"));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <FanReportsCard from={FROM} to={TO} accountId="7" />
      </QueryClientProvider>,
    );
    expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
  });
});

describe("growthSeries", () => {
  const rows = [
    { day: "2026-03-02", new_fans: 1, renewed_fans: 0 },
    { day: "2026-03-08", new_fans: 2, renewed_fans: 1 },
    { day: "2026-03-09", new_fans: 0, renewed_fans: 4 },
  ];

  it("sums days into weeks from the Agency's week start", () => {
    const monday = growthSeries(rows, "week", "monday", "2026-03-01", "2026-03-10");
    expect(monday.labels).toEqual(["Feb 23", "Mar 2", "Mar 9"]);
    expect(monday.lines[0].values).toEqual([0, 4, 4]);
    const sunday = growthSeries(rows, "week", "sunday", "2026-03-01", "2026-03-10");
    expect(sunday.labels).toEqual(["Mar 1", "Mar 8"]);
    expect(sunday.lines[0].values).toEqual([1, 7]);
  });

  it("sums days into months, and spans the rows when the window has no days", () => {
    const month = growthSeries(rows, "month", "monday");
    expect(month.labels).toEqual(["Mar 2026"]);
    expect(month.lines.map((l) => l.values)).toEqual([[8], [5], [3]]);
  });
});
