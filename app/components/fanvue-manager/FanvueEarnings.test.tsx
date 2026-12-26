import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { FanvueReadsProvider, type FanvueReads, type ReadName, type RevenueResp } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides, type FixtureState } from "@/lib/fanvueFixtures";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

import { buildEarningsListQuery, buildEarningsQuery, EARNINGS_LIST_INITIAL, earningsInitial, earningsListView, earningsView, LIST_PAGE } from "./earningsView";

const NO_SALES = "No Fanvue sales in this range.";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const nav = vi.hoisted(() => {
  const go = (write: "replaceState" | "pushState") => (url: string) => {
    window.history[write](null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  return { replace: vi.fn(go("replaceState")), push: vi.fn(go("pushState")) };
});
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const subscribe = (cb: () => void) => {
    window.addEventListener("popstate", cb);
    return () => window.removeEventListener("popstate", cb);
  };
  return {
    usePathname: () => useSyncExternalStore(subscribe, () => window.location.pathname),
    useRouter: () => nav,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
    notFound: () => {
      throw new Error("NEXT_NOT_FOUND");
    },
    redirect: (to: string) => {
      throw new Error(`NEXT_REDIRECT ${to}`);
    },
  };
});

const flags: FeatureFlags = withFlags({ fansly_manager: true, fanvue_manager: true });
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));

const acct = (id: string, nickname: string): AccountMeta =>
  ({ id, nickname, platform: "fanvue", has_session: true, is_active: true, proxy_down: false });
const accounts = [acct("fv-a", "Creator A")];
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts } }),
  useActiveAccounts: () => accounts,
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => null }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";
import { withFlags } from "@/test-support/flags";

let overrides: FixtureOverrides = {};
let revenueImpl: (() => Promise<RevenueResp>) | null = null;
let healthImpl: FanvueReads["ingestHealth"] | null = null;
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    const base = { ...fixtureFanvueReads(overrides), ...(revenueImpl ? { revenue: revenueImpl } : {}), ...(healthImpl ? { ingestHealth: healthImpl } : {}) };
    spied = Object.fromEntries(Object.entries(base).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  }
  return spied as unknown as FanvueReads;
};
const reads = () => spied!;

const stubDesktop = (desktop: boolean) =>
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: desktop && q === "(min-width: 1024px)", media: q, addEventListener() {}, removeEventListener() {},
  }));

let fetchSpy: Mock;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 10, 30, 12));
  overrides = {};
  revenueImpl = null;
  healthImpl = null;
  spied = null;
  nav.replace.mockClear();
  fetchSpy = vi.fn(() => Promise.reject(new Error("a Manager page called fetch")));
  vi.stubGlobal("fetch", fetchSpy);
  stubDesktop(true);
});
afterEach(() => {
  expect(fetchSpy).not.toHaveBeenCalled();
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function openRoute(url: string) {
  window.history.replaceState(null, "", url);
  const u = new URL(url, "http://localhost");
  const [section, ...path] = u.pathname.split("/").slice(2);
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve({}) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const PAGE = "/fanvue-manager/settings/payouts/earnings-and-payouts";
const LIST = `${PAGE}/list`;
const TODAY = "2026-11-30";
const EARN_READS = ["revenue", "payoutStats", "earningsChart"] as const;
const noRefresh = (m: Mock) => expect(JSON.stringify(m.mock.calls)).not.toContain("refresh");
const region = (name: string) => screen.getByRole("region", { name });
const tiles = () => region("Earnings by kind");
const lastArgs = () => Object.fromEntries(EARN_READS.map((n) => [n, reads()[n].mock.lastCall?.[0]]));
const expectGreyed = (els: HTMLElement[], reason: string) => {
  for (const el of els) {
    expect(el).toHaveAttribute("aria-disabled", "true");
    expect(el).toHaveAttribute("data-oi-reason", reason);
    expect(el).toHaveAccessibleDescription(el.getAttribute("title")!);
    expect(el.getAttribute("title")).not.toMatch(/platform_lacks:|not wired:|not_built/);
  }
};

describe("Earnings and payouts", () => {
  it("a paused earnings feed for this Creator says so above the figures", async () => {
    const h = await fixtureFanvueReads().ingestHealth();
    const until = new Date(Date.now() + 30 * 60_000).toISOString().slice(0, -1);
    healthImpl = async () => ({ ...h, accounts: [{ ...h.accounts[0], account_id: "fv-a", current_status: "paused", paused_until: until }] });
    await openRoute(PAGE);
    expect(await screen.findByText("Fanvue sales sync is paused. Retrying in 30 min.")).toBeInTheDocument();
    expect(await within(tiles()).findByText("$319.82")).toBeInTheDocument();
  });

  it("opens on All for the last 30 days: tiles, chart and monthly totals, reads equal buildQuery", async () => {
    await openRoute(PAGE);
    expect(await within(tiles()).findByText("$319.82")).toBeInTheDocument();
    expect(within(tiles()).getByRole("group", { name: "Subscriptions" })).toHaveTextContent("$179.82");
    expect(within(tiles()).getByText("$179.82")).toHaveAttribute("title", "Net $143.85");
    expect(within(tiles()).getByRole("group", { name: "Posts" })).toHaveTextContent("$20");
    expect(within(tiles()).getByText("$20")).toHaveAttribute("title", "Net —");
    expect(within(tiles()).getByText("$319.82")).toHaveAttribute("title", "Net —");
    expect(within(tiles()).getByText("Gross, before Fanvue's fee.")).toBeInTheDocument();
    expect(screen.queryByText(/sync is paused/)).toBeNull();
    expect(await within(region("Earnings chart")).findByRole("img", { name: "All" })).toBeInTheDocument();
    const totals = region("Totals by month");
    expect(await within(totals).findByText("All: $384.78 gross · $307.82 net")).toBeInTheDocument();
    expect(within(within(totals).getByRole("list", { name: "By month, all sources" })).getAllByRole("listitem").map((li) => li.textContent))
      .toEqual(["November 2026$259.88 gross · $207.90 net", "October 2026$124.90 gross · $99.92 net"]);
    expect(screen.getByRole("radio", { name: "All" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText("Start date")).toHaveValue("2026-11-01");
    expect(lastArgs()).toEqual(buildEarningsQuery(earningsInitial(TODAY)));
    for (const n of EARN_READS) {
      expect(reads()[n]).toHaveBeenCalledTimes(1);
      noRefresh(reads()[n]);
    }
    expect(screen.getByRole("link", { name: "All earnings" })).toHaveAttribute("href", expect.stringContaining(LIST));
  });

  it("a source picks its chart series and totals on the client without a read", async () => {
    await openRoute(PAGE);
    await within(tiles()).findByText("$319.82");
    await screen.findByText("All: $384.78 gross · $307.82 net");
    await userEvent.click(screen.getByRole("radio", { name: "Messages" }));
    expect(screen.getByText("Messages: $95 gross · $76 net")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Net earnings · Messages" })).toBeInTheDocument();
    expect(within(region("Earnings chart")).getByRole("img", { name: "Messages" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "Posts" }));
    expect(screen.getByText("Posts: $30 gross · $24 net")).toBeInTheDocument();
    expect(within(region("Earnings chart")).getByRole("img", { name: "Posts" })).toBeInTheDocument();
    for (const n of EARN_READS) expect(reads()[n]).toHaveBeenCalledTimes(1);
    expect(reads().earningsChart).toHaveBeenCalledWith({ start: "2026-11-01", end: TODAY });
  });

  it("a date range re-reads all three; a refused range shows why and sends nothing", async () => {
    await openRoute(PAGE);
    await within(tiles()).findByText("$319.82");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-11-10" } });
    const want = buildEarningsQuery(earningsView(earningsInitial(TODAY), { type: "setRange", range: { from: "2026-11-10", to: TODAY } }))!;
    await waitFor(() => expect(lastArgs()).toEqual(want));
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "2026-11-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("The end date can't be before the start date.");
    expect(screen.queryByRole("region", { name: "Earnings by kind" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2024-11-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Selected time frame cannot be more than a year");
    for (const n of EARN_READS) expect(reads()[n]).toHaveBeenCalledTimes(2);
  });

  it("Payouts and Payout details are greyed with platform_lacks:payout_history and move no money", async () => {
    await openRoute(PAGE);
    await within(tiles()).findByText("$319.82");
    const greyed = [screen.getByRole("button", { name: /^Payouts/ }), screen.getByRole("button", { name: /^Payout details/ })];
    expectGreyed(greyed, "platform_lacks:payout_history");
    await userEvent.click(greyed[1]);
    expect(screen.getByRole("status")).toHaveTextContent("Fanvue's official API doesn't offer this");
    for (const n of EARN_READS) expect(reads()[n]).toHaveBeenCalledTimes(1);
  });

  it("on a phone the range picker spans the width and the source chips wrap", async () => {
    stubDesktop(false);
    await openRoute(PAGE);
    expect(await within(tiles()).findByText("$319.82")).toBeInTheDocument();
    expect(screen.getByLabelText("Start date").closest("[data-oi-control]")?.parentElement?.className).toMatch(/max-lg:w-full/);
    expect(screen.getByRole("radiogroup", { name: "Source" })).toHaveClass("flex-wrap", "[&>button]:max-sm:px-2.5");
  });
});

type Section = { read: (typeof EARN_READS)[number]; name: string; empty: string; failed: string };
const SECTIONS: [string, Section][] = [
  ["tiles", { read: "revenue", name: "Earnings by kind", empty: NO_SALES, failed: "Couldn't load earnings." }],
  ["chart", { read: "earningsChart", name: "Earnings chart", empty: "No earnings from this source in this range.", failed: "Couldn't load the earnings chart." }],
  ["statement", { read: "payoutStats", name: "Totals by month", empty: "No payout stats in this range.", failed: "Couldn't load payout stats." }],
];

describe("Earnings and payouts: every read state", () => {
  const openWith = (o: FixtureOverrides) => {
    overrides = o;
    return openRoute(PAGE);
  };

  it.each(SECTIONS)("%s: a skeleton while it loads", async (_k, s) => {
    await openWith({ [s.read]: "loading" });
    await waitFor(() => expect(reads()[s.read]).toHaveBeenCalled());
    expect(region(s.name).querySelector("[data-loading]")).toBeInTheDocument();
  });

  it.each(SECTIONS)("%s: its own empty line", async (_k, s) => {
    await openWith({ [s.read]: "empty" });
    expect(await within(region(s.name)).findByText(s.empty)).toBeInTheDocument();
    expect(within(region(s.name)).queryAllByRole("group")).toHaveLength(0);
  });

  it.each(SECTIONS)("%s: error, and Retry reads again with the same args and no refresh", async (_k, s) => {
    await openWith({ [s.read]: "error" });
    expect(await within(region(s.name)).findByText(s.failed)).toBeInTheDocument();
    await userEvent.click(within(region(s.name)).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads()[s.read]).toHaveBeenCalledTimes(2));
    const [a, b] = reads()[s.read].mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads()[s.read]);
  });

  it.each(SECTIONS)("%s: a lacking read greys only its section; the filters stay live", async (_k, s) => {
    await openWith({ [s.read]: { lacks: "some_gap" } });
    expect(await within(region(s.name)).findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:some_gap"] > p' })).toBeInTheDocument();
    expectGreyed([region(s.name)], "platform_lacks:some_gap");
    expect(screen.queryByText(s.failed)).toBeNull();
    expect(screen.getByRole("radio", { name: "Tips" })).not.toHaveAttribute("aria-disabled");
    expect(screen.getByLabelText("Start date")).toBeInTheDocument();
  });

  it("the shim's 501 on every read greys sections, tabs, source and range with the reason", async () => {
    await openWith({ revenue: { lacks: "earnings" }, payoutStats: { lacks: "earnings" }, earningsChart: { lacks: "earnings" } });
    await waitFor(() => expect(region("Earnings by kind")).toHaveAttribute("aria-disabled", "true"));
    const greyed = [
      ...SECTIONS.map(([, s]) => region(s.name)),
      ...within(screen.getByRole("radiogroup", { name: "Source" })).getAllByRole("radio"), screen.getByRole("button", { name: /^Date range/ }),
    ];
    expect(greyed).toHaveLength(9);
    expectGreyed(greyed, "platform_lacks:earnings");
    await userEvent.click(screen.getByRole("radio", { name: "Tips" }));
    expect(screen.getByRole("radio", { name: "All" })).toHaveAttribute("aria-checked", "true");
    for (const n of EARN_READS) expect(reads()[n]).toHaveBeenCalledTimes(1);
  });

  it("a gone connection shows the relink panel", async () => {
    await openWith({ revenue: "relink", payoutStats: "relink", earningsChart: "relink" });
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });
});

const items = () => within(region("Earnings")).getAllByRole("listitem").map((li) => li.textContent);
const day = (i: number) => `2026-10-${String(i + 1).padStart(2, "0")}`;

describe("Earnings list", () => {
  it("lists revenue rows newest first for 30 days; the read equals buildQuery", async () => {
    await openRoute(LIST);
    expect(await screen.findByText("5 of 5 shown")).toBeInTheDocument();
    expect(items()).toEqual([
      "SubscriptionsNov 29, 2026· 12 sales$119.88Net $95.90",
      "TipsNov 29, 2026· 7 sales$45Net $36",
      "SubscriptionsNov 28, 2026· 6 sales$59.94Net $47.95",
      "MessagesNov 26, 2026· 5 sales$75Net $60",
      "PostsNov 26, 2026· 1 sale$20Net —",
    ]);
    expect(reads().revenue.mock.calls).toEqual([[buildEarningsListQuery(EARNINGS_LIST_INITIAL, TODAY)]]);
    expect(screen.getByRole("radio", { name: "30 days" })).toHaveAttribute("aria-checked", "true");
    noRefresh(reads().revenue);
  });

  it("timeframe chips re-read from buildQuery; type chips filter without a read", async () => {
    await openRoute(LIST);
    await screen.findByText("5 of 5 shown");
    await userEvent.click(screen.getByRole("radio", { name: "Tips" }));
    expect(items()).toEqual(["TipsNov 29, 2026· 7 sales$45Net $36"]);
    await userEvent.click(screen.getByRole("radio", { name: "Subscriptions" }));
    expect(screen.getByText("2 of 2 shown")).toBeInTheDocument();
    expect(reads().revenue).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("radio", { name: "7 days" }));
    const v = earningsListView(EARNINGS_LIST_INITIAL, { type: "setTab", tab: "7d" });
    await waitFor(() => expect(reads().revenue).toHaveBeenLastCalledWith(buildEarningsListQuery(v, TODAY)));
    expect(reads().revenue).toHaveBeenLastCalledWith({ from: "2026-11-24", to: TODAY, group_by: "day", by_kind: true, include_net: true });
    expect(screen.getByRole("radio", { name: "Subscriptions" })).toHaveAttribute("aria-checked", "true");
  });

  it("a type with no rows says so", async () => {
    revenueImpl = async () => ({ rows: [{ day: TODAY, kind: null, total_cents: 100, count: 1, by_kind: [{ kind: "tip", total_cents: 100, count: 1 }] }] });
    await openRoute(LIST);
    await screen.findByText("1 of 1 shown");
    await userEvent.click(screen.getByRole("radio", { name: "Posts" }));
    expect(screen.getByText("No earnings of this type in this timeframe.")).toBeInTheDocument();
  });

  it("Load more reveals the next rows without a read", async () => {
    revenueImpl = async () => ({ rows: Array.from({ length: LIST_PAGE + 3 }, (_, i) =>
      ({ day: day(i), kind: null, total_cents: 100 + i, count: 1, by_kind: [{ kind: "tip", total_cents: 100 + i, count: 1 }] })) });
    await openRoute(LIST);
    expect(await screen.findByText(`${LIST_PAGE} of ${LIST_PAGE + 3} shown`)).toBeInTheDocument();
    expect(items()).toHaveLength(LIST_PAGE);
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(items()).toHaveLength(LIST_PAGE + 3);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    expect(reads().revenue).toHaveBeenCalledTimes(1);
  });

  it("on a phone the chips wrap", async () => {
    stubDesktop(false);
    await openRoute(LIST);
    await screen.findByText("5 of 5 shown");
    expect(screen.getByRole("radiogroup", { name: "Timeframe" })).toHaveClass("flex-wrap", "[&>button]:max-sm:px-2.5");
    expect(screen.getByRole("radiogroup", { name: "Type" })).toHaveClass("flex-wrap", "[&>button]:max-sm:px-2.5");
  });
});

describe("Earnings list: every read state", () => {
  const openWith = (state: FixtureState) => {
    overrides = { revenue: state };
    return openRoute(LIST);
  };

  it("a skeleton while it loads", async () => {
    await openWith("loading");
    await waitFor(() => expect(reads().revenue).toHaveBeenCalled());
    expect(region("Earnings").querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("its own empty line", async () => {
    await openWith("empty");
    expect(await within(region("Earnings")).findByText(NO_SALES)).toBeInTheDocument();
    expect(within(region("Earnings")).queryAllByRole("listitem")).toHaveLength(0);
  });

  it("error, and Retry reads again with the same args and no refresh", async () => {
    await openWith("error");
    expect(await screen.findByText("Couldn't load earnings.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().revenue).toHaveBeenCalledTimes(2));
    const [a, b] = reads().revenue.mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads().revenue);
  });

  it("a 501 greys the rows and both chip rows with the reason", async () => {
    await openWith({ lacks: "earnings" });
    expect(await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:earnings"] > p' })).toBeInTheDocument();
    const greyed = [region("Earnings"), ...screen.getAllByRole("radio")];
    expect(greyed).toHaveLength(10);
    expectGreyed(greyed, "platform_lacks:earnings");
    await userEvent.click(screen.getByRole("radio", { name: "7 days" }));
    expect(reads().revenue).toHaveBeenCalledTimes(1);
  });

  it("a gone connection shows the relink panel", async () => {
    await openWith("relink");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });
});
