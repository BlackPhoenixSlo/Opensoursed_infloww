import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { FanvueReadsProvider, type FanvueReads, type NotificationsParams, type NotificationsResp, type ReadName } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides, type FixtureState } from "@/lib/fanvueFixtures";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

import { fanvueListView } from "./fanvueListView";
import type { NotificationType } from "@/lib/fanvueManagerRoute";

import { NOTIFICATIONS_PAGE, buildNotificationsQuery, notificationsInitial, notificationsMore, type NotificationsView } from "./notificationsView";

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
let feedImpl: ((p?: NotificationsParams) => Promise<NotificationsResp>) | null = null;
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    const base = { ...fixtureFanvueReads(overrides), ...(feedImpl ? { notifications: feedImpl } : {}) };
    spied = Object.fromEntries(Object.entries(base).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  }
  return spied as unknown as FanvueReads;
};
const reads = () => spied!;

let fetchSpy: Mock;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-11-17T12:00:00Z"));
  overrides = {};
  spied = null;
  feedImpl = null;
  nav.replace.mockClear();
  nav.push.mockClear();
  fetchSpy = vi.fn(() => Promise.reject(new Error("a Manager page called fetch")));
  vi.stubGlobal("fetch", fetchSpy);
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

const at = (tab: string) => `/fanvue-manager/notifications/${tab}`;
const feed = () => screen.getByRole("region", { name: "Notifications" });
const tablist = () => screen.getByRole("tablist", { name: "Notification types" });
const tab = (label: string) => within(tablist()).getByRole("tab", { name: new RegExp(`^${label}`) });
const lines = () => within(feed()).getAllByRole("listitem").map((li) => li.querySelector("p")!.textContent);
const wantReads = (t: NotificationType, ...more: ReturnType<typeof notificationsMore>[]) =>
  buildNotificationsQuery(more.reduce(fanvueListView<NotificationsView>, notificationsInitial(t)))!
    .map((p, i) => [i === 0 ? { ...p, include_counts: 1 } : p]);
const PAYOUT_REASON = "platform_lacks:notifications_payout";
const noRefresh = (m: Mock) => expect(JSON.stringify(m.mock.calls)).not.toContain("refresh");
const notices = (n: number, from: number) => Array.from({ length: n }, (_, i) => ({
  id: 700000000008000 + from + i, type: "tip", createdAt: "2026-11-16T10:00:00Z", isRead: true,
  user: { id: 700000000007000 + from + i, name: `Synthetic ${from + i}`, username: `synthetic_${from + i}` },
}));

describe("Notifications", () => {
  it("uses the feed's unread counts without opening the count endpoint", async () => {
    const fixtures = fixtureFanvueReads();
    feedImpl = async () => ({ ...await fixtures.notifications(), counts: await fixtures.notificationCount() });
    await openRoute(at("all"));
    expect(await within(tab("All")).findByLabelText("6 unread")).toBeInTheDocument();
    expect(await within(feed()).findByText("Marcus D. sent a tip")).toBeInTheDocument();
    expect(reads().notifications.mock.calls).toEqual(wantReads("all"));
    expect(reads().notificationCount).not.toHaveBeenCalled();
  });

  it("/notifications/all hosts the feed rows, 12 type tabs and unread counts; the read matches buildQuery", async () => {
    await openRoute(at("all"));
    expect(await within(feed()).findByText("Marcus D. sent a tip")).toBeInTheDocument();
    expect(lines()).toEqual([
      "Marcus D. sent a tip", "Owen K. subscribed", "Theo R. made a purchase",
      "Rafael M. commented", "Jake W. sent a tip", "Henry B. subscribed",
    ]);
    expect(within(feed()).getAllByLabelText("Unread")).toHaveLength(2);
    expect(within(tablist()).getAllByRole("tab")).toHaveLength(12);
    expect(tab("All")).toHaveAttribute("aria-selected", "true");
    expect(await within(tab("All")).findByLabelText("6 unread")).toBeInTheDocument();
    expect(within(tab("Tips")).getByLabelText("2 unread")).toBeInTheDocument();
    expect(within(tab("Subscriptions")).getByLabelText("2 unread")).toBeInTheDocument();
    expect(within(tab("Comments")).queryByLabelText(/unread/)).toBeNull();
    expect(reads().notifications.mock.calls).toEqual(wantReads("all"));
    expect(reads().notifications.mock.calls[0][0]).not.toHaveProperty("type");
    noRefresh(reads().notifications);
    noRefresh(reads().notificationCount);
  });

  it("a tab opens its own URL, keeping the creator, and filters the read by its Shim type", async () => {
    await openRoute(`${at("all")}?creator=fv-a`);
    await within(feed()).findByText("Marcus D. sent a tip");
    await userEvent.click(tab("Tips"));
    expect(nav.push).toHaveBeenCalledWith(`${at("tips")}?creator=fv-a`);
    await waitFor(() => expect(tab("Tips")).toHaveAttribute("aria-selected", "true"));
    expect(tab("All")).toHaveAttribute("aria-selected", "false");
    await waitFor(() => expect(reads().notifications).toHaveBeenCalledTimes(2));
    expect(reads().notifications.mock.calls[1]).toEqual(wantReads("tips")[0]);
    expect(reads().notifications.mock.calls[1][0]).toMatchObject({ type: "tip", offset: 0 });
  });

  it.each([["comments", "Comments", "commented"], ["likes", "Likes", "favorited"], ["purchases", "Purchases", "purchases"], ["subscriptions", "Subscriptions", "subscribed"],
    ["follows", "Follows", "followed"], ["polls", "Polls", "poll"], ["promotions", "Promotions", "promotion"], ["account-health", "Account health", "account_health"], ["at-risk", "At risk", "at_risk"]] as const)(
    "opening /notifications/%s reads type %s", async (t, label, type) => {
      await openRoute(at(t));
      await within(feed()).findByText("Marcus D. sent a tip");
      expect(tab(label)).toHaveAttribute("aria-selected", "true");
      expect(reads().notifications.mock.calls).toEqual(wantReads(t));
      expect(reads().notifications.mock.calls[0][0]).toMatchObject({ type });
      expect(tab(label).querySelector("[aria-disabled]")).toBeNull();
    });

  it("/notifications/payouts is a platform lack: it says so and sends no feed read", async () => {
    await openRoute(at("payouts"));
    expect(await within(feed()).findByText("Fanvue's official API doesn't offer this", { selector: "p" })).toBeInTheDocument();
    expect(feed()).toHaveAttribute("data-oi-reason", PAYOUT_REASON);
    expect(within(feed()).queryByText(/platform_lacks:/, { ignore: ".sr-only, script, style" })).toBeNull();
    expect(tab("Payouts")).toHaveAttribute("aria-selected", "true");
    expect(feed()).toHaveAttribute("data-oi-control", "/notifications/{type}#payouts");
    expect(feed()).toHaveAttribute("aria-disabled", "true");
    expect(feed()).toHaveAttribute("data-oi-reason", PAYOUT_REASON);
    expect(feed()).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    expect(within(feed()).queryByText("No notifications here yet.")).toBeNull();
    await userEvent.click(feed());
    expect(within(feed()).getByRole("status")).toHaveTextContent("Fanvue's official API doesn't offer this");
    await waitFor(() => expect(reads().notificationCount).toHaveBeenCalled());
    expect(reads().notifications).not.toHaveBeenCalled();
  });

  it("only the Payouts tab is greyed with the lack and goes nowhere; Follows navigates", async () => {
    await openRoute(at("all"));
    await within(feed()).findByText("Marcus D. sent a tip");
    const grey = within(tab("Payouts")).getByText("Payouts");
    expect(grey).toHaveAttribute("data-oi-control", "/notifications/{type}#payouts");
    expect(grey).toHaveAttribute("aria-disabled", "true");
    expect(grey).toHaveAttribute("data-oi-reason", PAYOUT_REASON);
    expect(grey).toHaveAttribute("data-oi-reason", PAYOUT_REASON);
    expect(grey).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    expect(within(tab("Payouts")).queryByText(/platform_lacks:/, { ignore: ".sr-only, script, style" })).toBeNull();
    for (const label of ["All", "Comments", "Follows", "Likes", "Purchases", "Subscriptions", "Tips", "Polls", "Promotions", "Account health", "At risk"]) {
      expect(tab(label).querySelector("[aria-disabled]")).toBeNull();
    }
    await userEvent.click(grey);
    expect(screen.getByRole("status")).toHaveTextContent("Fanvue's official API doesn't offer this");
    await userEvent.click(tab("Payouts"));
    expect(nav.push).not.toHaveBeenCalled();
    expect(tab("All")).toHaveAttribute("aria-selected", "true");
    expect(reads().notifications).toHaveBeenCalledTimes(1);
    await userEvent.click(tab("Follows"));
    expect(nav.push).toHaveBeenCalledWith(at("follows"));
  });

  it("an unknown type is a 404", async () => {
    await expect(openRoute(at("bogus"))).rejects.toThrow("NEXT_NOT_FOUND");
  });

  it("Mark all as read is hidden: Fanvue has no notification read marking", async () => {
    await openRoute(at("all"));
    await within(feed()).findByText("Marcus D. sent a tip");
    expect(screen.queryByRole("button", { name: "Mark all as read" })).toBeNull();
    expect(within(feed()).getAllByLabelText("Unread")).toHaveLength(2);
  });


  it("Load more reads the next offset from buildQuery", async () => {
    feedImpl = async (p) => ({ list: notices(p?.offset ? 2 : NOTIFICATIONS_PAGE, p?.offset ?? 0), hasMore: !p?.offset });
    await openRoute(at("tips"));
    await within(feed()).findByText("Synthetic 0 sent a tip");
    expect(lines()).toHaveLength(NOTIFICATIONS_PAGE);
    await userEvent.click(within(feed()).getByRole("button", { name: "Load more" }));
    expect(await within(feed()).findByText("Synthetic 21 sent a tip")).toBeInTheDocument();
    expect(lines()).toHaveLength(NOTIFICATIONS_PAGE + 2);
    expect(reads().notifications.mock.calls).toEqual(wantReads("tips", notificationsMore(1)));
    expect(reads().notifications.mock.calls.map(([p]) => p.offset)).toEqual([0, 20]);
    expect(within(feed()).queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("a count read the Official API lacks greys the unread badge with its reason and keeps the feed", async () => {
    overrides = { notificationCount: { lacks: "notifications_count" } };
    await openRoute(at("all"));
    await within(feed()).findByText("Marcus D. sent a tip");
    const badge = await screen.findByLabelText("Unread notifications");
    expect(badge).toHaveAttribute("data-oi-control", "/notifications/{type}#unread");
    expect(badge).toHaveAttribute("aria-disabled", "true");
    expect(badge).toHaveAttribute("data-oi-reason", "platform_lacks:notifications_count");
    expect(badge).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    expect(within(tablist()).queryByLabelText(/\d unread/)).toBeNull();
    await userEvent.click(badge);
    expect(screen.getByRole("status")).toHaveTextContent("Fanvue's official API doesn't offer this");
    expect(badge).toHaveAttribute("data-oi-reason", "platform_lacks:notifications_count");
    expect(feed()).not.toHaveAttribute("aria-disabled");
  });

  it("a failed count read drops the badges without greying them", async () => {
    overrides = { notificationCount: "error" };
    await openRoute(at("all"));
    await within(feed()).findByText("Marcus D. sent a tip");
    await waitFor(() => expect(reads().notificationCount).toHaveBeenCalled());
    expect(within(tablist()).queryByLabelText(/unread/)).toBeNull();
    expect(screen.queryByLabelText("Unread notifications")).toBeNull();
  });
});

describe("Notifications: every read state", () => {
  const openWith = (state: FixtureState) => {
    overrides = { notifications: state };
    return openRoute(at("all"));
  };

  it("a skeleton while it loads", async () => {
    await openWith("loading");
    await waitFor(() => expect(reads().notifications).toHaveBeenCalled());
    expect(feed().querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("its own empty line", async () => {
    await openWith("empty");
    expect(await within(feed()).findByText("No notifications here yet.")).toBeInTheDocument();
  });

  it("error, and Retry reads again with the same args and no refresh", async () => {
    await openWith("error");
    expect(await within(feed()).findByText("Couldn't load notifications.")).toBeInTheDocument();
    await userEvent.click(within(feed()).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().notifications).toHaveBeenCalledTimes(2));
    const [a, b] = reads().notifications.mock.calls;
    expect(b).toEqual(a);
    noRefresh(reads().notifications);
  });

  it("a read the Official API lacks greys the tabs and the feed with its reason", async () => {
    await openWith({ lacks: "notif_gap" });
    expect(await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:notif_gap"] > p' })).toBeInTheDocument();
    const greyed = [tablist().closest("[data-oi-control]")!, feed()];
    expect(greyed.map((el) => el.getAttribute("data-oi-control"))).toEqual(["/notifications/{type}#tabs", "/notifications/{type}#list"]);
    for (const el of greyed) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAttribute("data-oi-reason", "platform_lacks:notif_gap");
      expect(el).toHaveAccessibleDescription("Fanvue's official API doesn't offer this");
    }
    await userEvent.click(tab("Tips"));
    expect(nav.push).not.toHaveBeenCalled();
    expect(tab("All")).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByText("Couldn't load notifications.")).toBeNull();
    expect(reads().notifications).toHaveBeenCalledTimes(1);
  });

  it("a gone connection shows the relink panel", async () => {
    await openWith("relink");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
  });

  it("keeps notification tabs on one scrollable row on phone", async () => {
    await openRoute(at("all"));
    await screen.findByRole("tablist", { name: "Notification types" });
    expect(tablist()).toHaveClass("overflow-x-auto");
    expect(tablist()).not.toHaveClass("max-sm:flex-wrap");
  });
});
