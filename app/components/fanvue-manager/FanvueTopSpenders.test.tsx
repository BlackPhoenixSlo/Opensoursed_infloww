import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { FanvueReadsProvider, type FanvueReads, type ReadName, type TopSpendersParams, type TopSpendersResp } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides, type FixtureState } from "@/lib/fanvueFixtures";
import { RelayError } from "@/lib/relay";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

import { localDay } from "./fanvueDays";
import type { ListAction } from "./fanvueListView";
import { buildTopQuery, topInitial, topMore, topReducer, type TopView } from "./topSpendersView";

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
let topImpl: ((p?: TopSpendersParams) => Promise<TopSpendersResp>) | null = null;
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    const base = { ...fixtureFanvueReads(overrides), ...(topImpl ? { topSpenders: topImpl } : {}) };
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
  vi.setSystemTime(new Date("2026-11-17T12:00:00Z"));
  overrides = {};
  spied = null;
  topImpl = null;
  nav.replace.mockClear();
  nav.push.mockClear();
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
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve(Object.fromEntries(u.searchParams)) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const URL_ = "/fanvue-manager/insights/top-spenders";
const start = () => topInitial(localDay());
const after = (...as: ListAction<TopView>[]) => as.reduce(topReducer, start());
const section = () => screen.getByRole("region", { name: "Top spenders" });
const fans = () => within(section()).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0].querySelector("p")!.textContent);
const noRefresh = (m: Mock) => expect(JSON.stringify(m.mock.calls)).not.toContain("refresh");
const users = (n: number, from: number) => Array.from({ length: n }, (_, i) => ({
  id: 700000000009000 + from + i, name: `Synthetic ${from + i}`, username: `synthetic_${from + i}`,
  subscribedOnData: { totalSumm: 500 - from - i, subscribesSumm: 0, tipsSumm: 0, messagesSumm: 0 },
}));

describe("Top spenders", () => {
  it("lists top spenders for the last 30 days by total; the read matches buildQuery", async () => {
    await openRoute(URL_);
    expect(await within(section()).findByText("Marcus D.")).toBeInTheDocument();
    expect(fans()).toEqual(["Marcus D.", "Owen K.", "Theo R.", "Rafael M.", "Jake W."]);
    expect(within(section()).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Fan", "Total"]);
    expect(within(section()).getAllByRole("row")[1]).toHaveTextContent("$146.98");
    expect(screen.getByRole("radio", { name: "Total" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText("Start date")).toHaveValue(start().view.range!.from);
    expect(screen.getByLabelText("End date")).toHaveValue(start().view.range!.to);
    expect(reads().topSpenders.mock.calls).toEqual(buildTopQuery(start())!.map((p) => [p]));
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    noRefresh(reads().topSpenders);
  });

  it("sort reads by the picked column; the read matches buildQuery", async () => {
    await openRoute(URL_);
    await within(section()).findByText("Marcus D.");
    await userEvent.click(screen.getByRole("radio", { name: "Tips" }));
    expect(screen.getByRole("radio", { name: "Tips" })).toHaveAttribute("aria-checked", "true");
    await waitFor(() => expect(reads().topSpenders).toHaveBeenCalledTimes(2));
    expect(reads().topSpenders.mock.calls[1]).toEqual(buildTopQuery(after({ type: "setSort", sort: "tips" })));
    expect(reads().topSpenders.mock.calls[1][0]).toMatchObject({ by: "tips" });
  });

  it("a sort the Relay hasn't built shows Not built yet in the table, and the sort and period stay usable to go back", async () => {
    topImpl = async (p) => {
      if (p?.by && p.by !== "total") {
        const detail = `not_built:subscribers_top_${p.by}`;
        throw new RelayError(501, { ok: false, error: "fanvue", detail }, detail);
      }
      return { users: users(3, 0).map((u) => ({ ...u, subscribedOnData: { totalSumm: u.subscribedOnData.totalSumm } })), hasMore: false };
    };
    await openRoute(URL_);
    await within(section()).findByText("Synthetic 0");
    await userEvent.click(screen.getByRole("radio", { name: "Tips" }));
    const grey = await within(section()).findByText("Not built yet", { selector: '[data-oi-reason="not wired: not_built:subscribers_top_tips"] > p' });
    expect(grey).toBeInTheDocument();
    expect(section()).toHaveAttribute("data-oi-reason", "not wired: not_built:subscribers_top_tips");
    expect(screen.queryByText("Couldn't load top spenders.")).toBeNull();
    for (const r of screen.getAllByRole("radio")) expect(r).not.toHaveAttribute("aria-disabled");
    expect(screen.getByLabelText("Start date")).not.toHaveAttribute("aria-disabled");
    await userEvent.click(screen.getByRole("radio", { name: "Total" }));
    expect(screen.getByRole("radio", { name: "Total" })).toHaveAttribute("aria-checked", "true");
    expect(await within(section()).findByText("Synthetic 0")).toBeInTheDocument();
    expect(within(section()).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Fan", "Total"]);
  });

  it("the period sends start and end; a refused period shows why and sends no read", async () => {
    await openRoute(URL_);
    await within(section()).findByText("Marcus D.");
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-11-10" } });
    await waitFor(() => expect(reads().topSpenders).toHaveBeenCalledTimes(2));
    expect(reads().topSpenders.mock.calls[1]).toEqual(buildTopQuery(after({ type: "setRange", range: { from: "2026-11-10", to: start().view.range!.to } })));
    expect(reads().topSpenders.mock.calls[1][0]).toMatchObject({ start: "2026-11-10", end: start().view.range!.to });
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-11-30" } });
    expect(screen.getByRole("alert")).toHaveTextContent("The end date can't be before the start date.");
    expect(screen.queryByRole("region", { name: "Top spenders" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2024-11-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Selected time frame cannot be more than a year");
    expect(reads().topSpenders).toHaveBeenCalledTimes(2);
  });

  it("Load more reads from the rows already loaded, so a short relay page still pages right; a sort change starts over", async () => {
    const SHORT = 7;
    topImpl = async (p) => {
      const at = p?.offset ?? 0;
      return { users: users(at < 2 * SHORT ? SHORT : 2, at), hasMore: at < 2 * SHORT };
    };
    await openRoute(URL_);
    await within(section()).findByText("Synthetic 0");
    expect(fans()).toHaveLength(SHORT);
    expect(within(section()).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Fan", "Total", "Subscriptions", "Tips", "Messages"]);
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await within(section()).findByText("Synthetic 13")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await within(section()).findByText("Synthetic 15")).toBeInTheDocument();
    expect(fans()).toEqual(Array.from({ length: 2 * SHORT + 2 }, (_, i) => `Synthetic ${i}`));
    expect(reads().topSpenders.mock.calls).toEqual(buildTopQuery(after(topMore(SHORT), topMore(2 * SHORT)))!.map((p) => [p]));
    expect(reads().topSpenders.mock.calls.map(([p]) => p.offset)).toEqual([0, 7, 14]);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    await userEvent.click(screen.getByRole("radio", { name: "Messages" }));
    await waitFor(() => expect(fans()).toHaveLength(SHORT));
    expect(reads().topSpenders.mock.calls.at(-1)).toEqual(buildTopQuery(after(topMore(SHORT), { type: "setSort", sort: "messages" })));
    expect(reads().topSpenders.mock.calls.map(([p]) => [p.by, p.offset])).toEqual([["total", 0], ["total", 7], ["total", 14], ["messages", 0]]);
  });

  it("on a phone the table keeps Fan, Total and the sorted column, and the period spans the width", async () => {
    stubDesktop(false);
    topImpl = async () => ({ users: users(3, 0), hasMore: false });
    await openRoute(URL_);
    await within(section()).findByText("Synthetic 0");
    expect(within(section()).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Fan", "Total"]);
    expect(screen.getByLabelText("Start date").parentElement).toHaveClass("max-lg:w-full");
    await userEvent.click(screen.getByRole("radio", { name: "Tips" }));
    await waitFor(() => expect(within(section()).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Fan", "Total", "Tips"]));
  });

  it("the Insights Top spenders tab links here, keeping the creator", async () => {
    await openRoute("/fanvue-manager/insights?tab=top&creator=fv-a");
    const link = await screen.findByRole("link", { name: "All top spenders →" });
    expect(link).toHaveAttribute("href", "/fanvue-manager/insights/top-spenders?creator=fv-a");
    expect(link).toHaveAttribute("data-oi-control", "nav#/insights/top-spenders");
  });
});

describe("Top spenders: every read state", () => {
  const openWith = (state: FixtureState) => {
    overrides = { topSpenders: state };
    return openRoute(URL_);
  };

  it("a skeleton while it loads", async () => {
    await openWith("loading");
    await waitFor(() => expect(reads().topSpenders).toHaveBeenCalled());
    expect(section().querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("its own empty line", async () => {
    await openWith("empty");
    expect(await within(section()).findByText("No spenders in this range.")).toBeInTheDocument();
  });

  it("error, and Retry reads again with the same args and no refresh", async () => {
    await openWith("error");
    expect(await within(section()).findByText("Couldn't load top spenders.")).toBeInTheDocument();
    await userEvent.click(within(section()).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().topSpenders).toHaveBeenCalledTimes(2));
    const [a, b] = reads().topSpenders.mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads().topSpenders);
  });

  it("a read the Official API lacks greys the table, sort and period with its reason", async () => {
    await openWith({ lacks: "top_gap" });
    expect(await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:top_gap"] > p' })).toBeInTheDocument();
    const greyed = [section(), ...screen.getAllByRole("radio"), screen.getByRole("button", { name: /^Period/ })];
    expect(greyed).toHaveLength(6);
    for (const el of greyed) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAttribute("data-oi-reason", "platform_lacks:top_gap");
      expect(el).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    }
    await userEvent.click(screen.getByRole("radio", { name: "Tips" }));
    expect(screen.getByRole("radio", { name: "Total" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("status")).toHaveTextContent("Fanvue's official API doesn't offer this");
    expect(screen.queryByText("Couldn't load top spenders.")).toBeNull();
    expect(reads().topSpenders).toHaveBeenCalledTimes(1);
  });

  it("a gone connection shows the relink panel", async () => {
    await openWith("relink");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });
});
