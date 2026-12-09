import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { FanvueReadsProvider, type FanvueReads, type ReadName, type SpendingResp } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides, type FixtureState } from "@/lib/fanvueFixtures";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";


vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const nav = vi.hoisted(() => {
  const go = (write: "replaceState" | "pushState") => (url: string) => {
    window.history[write](null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  return { replace: vi.fn(go("replaceState")), push: vi.fn(go("pushState")), go };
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

const flags: FeatureFlags = { fansly_manager: true, fanvue_manager: true, leak_tracker: false, privacy_manager: false };
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));

const acct = (id: string, nickname: string): AccountMeta =>
  ({ id, nickname, platform: "fanvue", has_session: true, is_active: true, proxy_down: false });
const accounts = [acct("fv-a", "Creator A"), acct("fv-b", "Creator B")];
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts } }),
  useActiveAccounts: () => accounts,
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => null }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";

let overrides: FixtureOverrides = {};
let impls: Partial<FanvueReads> = {};
const made = new Map<string, Record<ReadName, Mock>>();
const factory = (accountId: string): FanvueReads => {
  if (made.has(accountId)) return made.get(accountId) as unknown as FanvueReads;
  const base = { ...fixtureFanvueReads(accountId === "fv-a" ? overrides : {}), ...(accountId === "fv-a" ? impls : {}) };
  const spied = Object.fromEntries(Object.entries(base).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  made.set(accountId, spied);
  return spied as unknown as FanvueReads;
};
const reads = (accountId = "fv-a") => made.get(accountId)!;

const stubDesktop = (desktop: boolean) =>
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: desktop && q === "(min-width: 1024px)", media: q, addEventListener() {}, removeEventListener() {},
  }));

let fetchSpy: Mock;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 10, 30, 12));
  overrides = {};
  impls = {};
  made.clear();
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

async function openRoute(url = "/fanvue-manager/insights") {
  window.history.replaceState(null, "", url);
  const u = new URL(url, "http://localhost");
  const [section, ...path] = u.pathname.split("/").slice(2);
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve({}) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const root = () => screen.getByTestId("fanvue-manager");
const tab = (name: string) => screen.getByRole("tab", { name });
const NOV = { from: "2026-11-01", to: "2026-11-30" };
const INSIGHT_READS = ["earningsChart", "revenue", "subscribersChart", "topSpenders", "fanRetention", "spending"] as const;
const called = (accountId = "fv-a") => INSIGHT_READS.filter((n) => reads(accountId)[n].mock.calls.length > 0);
const tiles = () => screen.getByRole("region", { name: "Revenue by kind" });
const card = (title: string) => screen.getByRole("heading", { name: title }).closest("[data-oi-control]") as HTMLElement;

describe("Insights: tabs, range, URL", () => {
  it("opens on earnings for the last 30 days: revenue by kind tiles and the earnings chart, nothing else read", async () => {
    await openRoute();
    expect(await within(tiles()).findByText("$319.82")).toBeInTheDocument();
    expect(within(tiles()).getByRole("group", { name: "Subscriptions" })).toHaveTextContent("$179.82");
    expect(within(tiles()).getByText("$179.82")).toHaveAttribute("title", "Net $143.85");
    expect(within(tiles()).getByRole("group", { name: "Tips" })).toHaveTextContent("$45");
    expect(within(tiles()).getByRole("group", { name: "Messages" })).toHaveTextContent("$75");
    expect(within(tiles()).getByRole("group", { name: "Posts" })).toHaveTextContent("$20");
    expect(within(tiles()).getByText("Gross, before Fanvue's fee.")).toBeInTheDocument();
    expect(await within(card("Net earnings")).findByRole("img", { name: "Earnings" })).toBeInTheDocument();
    expect(tab("Earnings")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByLabelText("Start date")).toHaveValue(NOV.from);
    expect(screen.getByLabelText("End date")).toHaveValue(NOV.to);
    expect(called()).toEqual(["earningsChart", "revenue"]);
    expect(reads().earningsChart).toHaveBeenCalledWith({ start: NOV.from, end: NOV.to });
    expect(reads().revenue).toHaveBeenCalledWith({ from: NOV.from, to: NOV.to, group_by: "kind", include_net: true });
    expect(screen.getByText("Insights", { selector: "h1, h2, h3" })).toBeInTheDocument();
  });

  it("the subscribers tab writes the URL and reads only the subscribers chart", async () => {
    await openRoute("/fanvue-manager/insights?creator=fv-a");
    await within(tiles()).findByText("$319.82");
    await userEvent.click(tab("Subscribers"));
    expect(nav.replace).toHaveBeenLastCalledWith(
      `/fanvue-manager/insights?creator=fv-a&tab=subscribers&from=${NOV.from}&to=${NOV.to}`, { scroll: false });
    expect(await within(card("Subscribers")).findByText("7 new in this range")).toBeInTheDocument();
    expect(within(card("Subscribers")).getByRole("img", { name: "New subscribers" })).toBeInTheDocument();
    const ticks = [...within(card("Subscribers")).getByRole("img", { name: "New subscribers" }).closest("svg")!.querySelectorAll("text[text-anchor='end']")]
      .map((t) => t.textContent).filter(Boolean);
    expect(ticks.length).toBeGreaterThan(1);
    expect(new Set(ticks).size).toBe(ticks.length);
    expect(reads().subscribersChart).toHaveBeenCalledWith({ start: NOV.from, end: NOV.to, by: "total" });
    expect(reads().earningsChart).toHaveBeenCalledTimes(1);
    expect(reads().revenue).toHaveBeenCalledTimes(1);
    expect(reads().topSpenders).not.toHaveBeenCalled();
    expect(screen.queryByRole("region", { name: "Revenue by kind" })).not.toBeInTheDocument();
  });

  it("the top spenders tab shows the table from its own read only", async () => {
    await openRoute("/fanvue-manager/insights?tab=top");
    const table = await within(card("Top spenders")).findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Fan", "Total"]);
    const first = within(table).getAllByRole("row")[1];
    expect(first).toHaveTextContent("Marcus D.");
    expect(first).toHaveTextContent("@marcus_tx");
    expect(first).toHaveTextContent("$146.98");
    expect(first.querySelector("img")!.getAttribute("src")).toMatch(/^\/img\?/);
    expect(called()).toEqual(["topSpenders"]);
    expect(reads().topSpenders).toHaveBeenCalledWith({ by: "total", start: NOV.from, end: NOV.to });
  });

  it("the fan retention tab shows the newest weekly snapshot from its own read, with no date range", async () => {
    await openRoute("/fanvue-manager/insights?tab=retention");
    const c = await waitFor(() => card("Fan retention"));
    expect(await within(c).findByText("Week of Nov 23")).toBeInTheDocument();
    for (const [label, value] of [
      ["Active paid fans", "41"], ["New paid fans", "5"], ["Churned paid fans", "3"], ["Churn rate", "7.9%"],
      ["Revenue", "$412.50"], ["Revenue lost", "$49"], ["Fan lifetime value", "$58.20"],
    ]) expect(within(c).getByRole("group", { name: label })).toHaveTextContent(value);
    expect(screen.queryByLabelText("Start date")).toBeNull();
    expect(called()).toEqual(["fanRetention"]);
    expect(reads().fanRetention).toHaveBeenCalledWith();
  });

  it("the refunds tab lists refunds and chargebacks for the range, and Load more passes the opaque cursor", async () => {
    const page = (n: number, nextCursor: string | null): SpendingResp => ({
      list: [{ date: `2026-11-${10 + n}T09:00:00.000Z`, gross: -(n + 1), net: -n, source: n % 2 ? "refund" : "chargeback", postId: null,
        user: { id: 700000000000100 + n, name: `Fan ${n}.`, username: `fan_${n}` } }],
      nextCursor, hasMore: nextCursor !== null,
    });
    impls = { spending: async (p) => (p?.cursor === "Y3Vyc29yLTE" ? page(1, null) : page(0, "Y3Vyc29yLTE")) };
    await openRoute("/fanvue-manager/insights?tab=refunds");
    const c = await waitFor(() => card("Refunds & chargebacks"));
    const table = await within(c).findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Date", "Fan", "Type", "Amount"]);
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent(/Nov 10.*Fan 0\.@fan_0Chargeback-\$1$/);
    expect(reads().spending).toHaveBeenLastCalledWith({ start: NOV.from, end: NOV.to });
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(3));
    expect(within(table).getAllByRole("row")[2]).toHaveTextContent(/Nov 11.*Refund-\$2$/);
    expect(reads().spending).toHaveBeenLastCalledWith({ start: NOV.from, end: NOV.to, cursor: "Y3Vyc29yLTE" });
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    expect(called()).toEqual(["spending"]);
  });

  it("the refunds tab reads the fixture sample: negative amounts and no message link", async () => {
    await openRoute("/fanvue-manager/insights?tab=refunds");
    const table = await within(await waitFor(() => card("Refunds & chargebacks"))).findByRole("table");
    expect(within(table).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual([
      "Nov 20Owen K.@owenk88Chargeback-$24.99", "Nov 12Rafael M.@rafael_mtlRefund-$9.99", "Nov 3Marcus D.@marcus_txRefund-$15",
    ]);
    expect(within(table).queryByRole("link")).toBeNull();
  });

  it("a range change writes the URL and re-reads only the open tab with the new dates", async () => {
    await openRoute("/fanvue-manager/insights?tab=subscribers");
    await within(card("Subscribers")).findByText("7 new in this range");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-11-15" } });
    expect(nav.replace).toHaveBeenLastCalledWith(
      "/fanvue-manager/insights?tab=subscribers&from=2026-11-15&to=2026-11-30", { scroll: false });
    await waitFor(() => expect(reads().subscribersChart).toHaveBeenLastCalledWith({ start: "2026-11-15", end: NOV.to, by: "total" }));
    expect(reads().subscribersChart).toHaveBeenCalledTimes(2);
    expect(called()).toEqual(["subscribersChart"]);
    expect(screen.getByLabelText("Start date")).toHaveValue("2026-11-15");
  });

  it("a cleared date changes nothing", async () => {
    await openRoute();
    await within(tiles()).findByText("$319.82");
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "" } });
    expect(nav.replace).not.toHaveBeenCalled();
    expect(reads().revenue).toHaveBeenCalledTimes(1);
  });

  it("a linked view opens as linked, for the linked creator", async () => {
    await openRoute("/fanvue-manager/insights?creator=fv-b&tab=top&from=2026-10-01&to=2026-10-31");
    await within(card("Top spenders")).findByRole("table");
    expect(tab("Top spenders")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByLabelText("Start date")).toHaveValue("2026-10-01");
    expect(reads("fv-b").topSpenders).toHaveBeenCalledWith({ by: "total", start: "2026-10-01", end: "2026-10-31" });
    expect(made.has("fv-a")).toBe(false);
  });

  it("Back and Forward move between views", async () => {
    await openRoute();
    await within(tiles()).findByText("$319.82");
    act(() => nav.go("pushState")("/fanvue-manager/insights?tab=top"));
    expect(await within(card("Top spenders")).findByRole("table")).toBeInTheDocument();
    act(() => {
      window.history.back();
    });
    await waitFor(() => expect(window.location.search).toBe(""));
    act(() => window.dispatchEvent(new PopStateEvent("popstate")));
    expect(await within(tiles()).findByText("$319.82")).toBeInTheDocument();
    const [first, ...rest] = reads().revenue.mock.calls;
    for (const c of rest) expect(c).toEqual(first);
  });

  it("the AI chatbot tab is greyed with its Lacks reason and goes nowhere", async () => {
    await openRoute();
    await within(tiles()).findByText("$319.82");
    const ai = screen.getByRole("button", { name: "AI chatbot" });
    expect(ai).toHaveAttribute("data-oi-control", "nav#/insights?tab=aiChatbot");
    expect(ai).toHaveAttribute("aria-disabled", "true");
    expect(ai).toHaveAttribute("data-oi-reason", "platform_lacks:my_ai");
    expect(ai).not.toBeDisabled();
    await userEvent.click(ai);
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it.each(["earnings", "subscribers", "top", "retention", "refunds"])("every control on the %s tab carries data-oi-control", async (t) => {
    await openRoute(`/fanvue-manager/insights?tab=${t}`);
    await waitFor(() => expect(root().querySelector("svg path[role=img], table, [aria-label='Active paid fans']")).not.toBeNull());
    const controls = root().querySelectorAll("button, a, input, select, textarea, [role=combobox], [role=radio], [role=tab]");
    expect(controls.length).toBeGreaterThan(0);
    for (const el of controls) expect(el.closest("[data-oi-control]"), el.outerHTML.slice(0, 80)).not.toBeNull();
    expect(screen.getByRole("tablist", { name: "Insights views" }).closest("[data-oi-control]")).toHaveAttribute("data-oi-control", "/insights#tabs");
    if (t !== "retention") expect(screen.getByLabelText("Start date").closest("[data-oi-control]")).toHaveAttribute("data-oi-control", "/insights#range");
  });
});

type Section = { tab: string; read: ReadName; locate: () => HTMLElement; control: string; empty: string; failed: string };
const SECTIONS: [string, Section][] = [
  ["earnings tiles", { tab: "earnings", read: "revenue", locate: tiles, control: "/insights#tiles", empty: "No sales in this range.", failed: "Couldn't load revenue." }],
  ["earnings chart", { tab: "earnings", read: "earningsChart", locate: () => card("Net earnings"), control: "/insights#charts", empty: "No earnings in this range.", failed: "Couldn't load the earnings chart." }],
  ["subscribers chart", { tab: "subscribers", read: "subscribersChart", locate: () => card("Subscribers"), control: "/insights#charts", empty: "No new subscribers in this range.", failed: "Couldn't load the subscribers chart." }],
  ["top spenders", { tab: "top", read: "topSpenders", locate: () => card("Top spenders"), control: "/insights#top-spenders", empty: "No spenders in this range.", failed: "Couldn't load top spenders." }],
  ["fan retention", { tab: "retention", read: "fanRetention", locate: () => card("Fan retention"), control: "/insights#retention", empty: "No retention data yet.", failed: "Couldn't load fan retention." }],
  ["refunds", { tab: "refunds", read: "spending", locate: () => card("Refunds & chargebacks"), control: "/insights#refunds", empty: "No refunds or chargebacks in this range.", failed: "Couldn't load refunds and chargebacks." }],
];

describe("Insights: every read state", () => {
  const openWith = async (s: Section, state: FixtureState) => {
    overrides = { [s.read]: state };
    return openRoute(`/fanvue-manager/insights?tab=${s.tab}`);
  };

  it.each(SECTIONS)("%s: a skeleton while it loads", async (_k, s) => {
    await openWith(s, "loading");
    await waitFor(() => expect(reads()[s.read]).toHaveBeenCalled());
    expect(s.locate().querySelector("[data-loading]")).toBeInTheDocument();
  });

  it.each(SECTIONS)("%s: its own empty line", async (_k, s) => {
    await openWith(s, "empty");
    expect(await within(s.locate()).findByText(s.empty)).toBeInTheDocument();
  });

  it.each(SECTIONS)("%s: error, and Retry reads again with the same args and no refresh", async (_k, s) => {
    await openWith(s, "error");
    expect(await within(s.locate()).findByText(s.failed)).toBeInTheDocument();
    const retry = within(s.locate()).getByRole("button", { name: "Retry" });
    expect(retry).toHaveAttribute("data-oi-control", "shell#retry");
    await userEvent.click(retry);
    await waitFor(() => expect(reads()[s.read]).toHaveBeenCalledTimes(2));
    const [a, b] = reads()[s.read].mock.calls;
    expect(b).toEqual(a);
    expect(JSON.stringify(a)).not.toContain("refresh");
  });

  it.each(SECTIONS)("%s: a read the Official API lacks shows greyed with its reason", async (_k, s) => {
    await openWith(s, { lacks: "some_gap" });
    const reason = await within(s.locate()).findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:some_gap"] > p' });
    expect(reason.closest("[aria-disabled='true']")).toHaveAttribute("data-oi-reason", "platform_lacks:some_gap");
    const section = s.locate();
    expect(section).toHaveAttribute("data-oi-control", s.control);
    expect(section).toHaveAttribute("aria-disabled", "true");
    expect(section).toHaveAttribute("data-oi-reason", "platform_lacks:some_gap");
    expect(screen.queryByText(s.failed)).not.toBeInTheDocument();
  });

  it.each(SECTIONS)("%s: a gone connection shows the relink panel", async (_k, s) => {
    await openWith(s, "relink");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Manage creators" })).toHaveAttribute("href", "/creators");
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });
});

describe("Insights on a phone", () => {
  it("one column: the range picker spans the width and top spenders keeps only Fan and Total", async () => {
    stubDesktop(false);
    await openRoute("/fanvue-manager/insights?tab=top");
    const table = await within(card("Top spenders")).findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Fan", "Total"]);
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent("$146.98");
    const grid = card("Top spenders").parentElement!;
    expect(grid.className).toMatch(/\bgrid-cols-1\b/);
    expect(grid.className).not.toMatch(/lg:grid-cols-/);
  });
});
