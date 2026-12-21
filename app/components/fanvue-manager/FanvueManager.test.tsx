import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { aiFixtureFetch } from "@/lib/fanvueAiFixtures";
import { FanvueReadsProvider, type FanvueReads, type ReadName } from "@/lib/fanvueReads";
import { FIXTURE_ACCOUNT_ID, fixtureFanvueReads, type FixtureOverrides } from "@/lib/fanvueFixtures";
import type { AccountMeta } from "@/lib/relayTypes";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

import { noticeLine } from "./FanvueNoticeRows";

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

vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));
vi.mock("@/hooks/useIsDesktop", () => ({ useIsDesktop: () => true }));

let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));

let accounts: AccountMeta[] = [];
let rosterFetching = false;
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, fetchStatus: rosterFetching ? "fetching" : "idle", data: { accounts } }),
  useActiveAccounts: () => accounts,
}));

let granted: Set<string> | null = null;
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => granted }));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => granted !== null }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

const useScope = vi.hoisted(() => vi.fn(() => ({ accountId: null, setAccountId: () => {} })));
vi.mock("@/contexts/ScopeContext", () => ({ useScope, useEventScopeOverride: () => {} }));

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";

const acct = (id: string, nickname: string, extra: Partial<AccountMeta> = {}): AccountMeta =>
  ({ id, nickname, platform: "fanvue", has_session: true, is_active: true, proxy_down: false, ...extra });
const A = acct("fv-a", "Creator A");
const B = acct("fv-b", "Creator B");
const OF = acct("of-1", "Creator OF", { platform: "onlyfans" });

let overrides: Record<string, FixtureOverrides> = {};
let tweaks: Record<string, Partial<FanvueReads>> = {};
const made = new Map<string, Record<ReadName, Mock>>();
const factory = (accountId: string): FanvueReads => {
  if (made.has(accountId)) return made.get(accountId) as unknown as FanvueReads;
  const base: FanvueReads = { ...fixtureFanvueReads(overrides[accountId] ?? {}), ...tweaks[accountId] };
  const spied = Object.fromEntries(Object.entries(base).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  made.set(accountId, spied);
  return spied as unknown as FanvueReads;
};
const reads = (accountId: string) => made.get(accountId)!;

let ai: ReturnType<typeof aiFixtureFetch>;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 10, 30, 12));
  flags = { fansly_manager: true, fanvue_manager: true, leak_tracker: false, privacy_manager: false };
  accounts = [OF, A, B];
  granted = null;
  overrides = {};
  tweaks = {};
  made.clear();
  nav.replace.mockClear();
  useScope.mockClear();
  ai = aiFixtureFetch();
  vi.stubGlobal("fetch", vi.fn(ai.fetch));
});
afterEach(() => {
  expect(ai.outside).toEqual([]);
  cleanup();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.useRealTimers();
});

async function openRoute(url = "/fanvue-manager/home", client?: Parameters<typeof renderWithProviders>[1]) {
  window.history.replaceState(null, "", url);
  const u = new URL(url, "http://localhost");
  const [section, ...path] = u.pathname.split("/").slice(2);
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve({}) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>, client);
}

const root = () => screen.getByTestId("fanvue-manager");
const identity = () => screen.getByTestId("fanvue-identity");
const card = (title: string) => screen.getByRole("heading", { name: title }).closest("section")!;

describe("flag gate", () => {
  it("waits for the flags: skeleton, no text, no read", async () => {
    flags = undefined;
    await openRoute();
    expect(root().querySelectorAll("[data-loading]").length).toBeGreaterThan(0);
    expect(root().textContent).toBe("");
    expect(made.size).toBe(0);
  });

  it("an Agency that stored it false sees not available, no read and no creator pick", async () => {
    flags = { fansly_manager: true, fanvue_manager: false, leak_tracker: false, privacy_manager: false };
    await openRoute();
    expect(screen.getByText("Fanvue Manager is not available.")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Creator" })).not.toBeInTheDocument();
    expect(made.size).toBe(0);
  });

  it("flag on opens Home", async () => {
    flags = { fansly_manager: false, fanvue_manager: true, leak_tracker: false, privacy_manager: false };
    await openRoute();
    expect(await within(identity()).findByText("Serena Holt")).toBeInTheDocument();
  });
});

describe("creator pick", () => {
  it("only a dead Fanvue creator: Reconnect Fanvue and Manage creators", async () => {
    accounts = [OF, acct("fv-dead", "Creator Dead", { session_dead_at: "2026-11-29T00:00:00Z" })];
    await openRoute();
    expect(screen.getByText("Reconnect Fanvue")).toBeInTheDocument();
    expect(screen.queryByText("No Fanvue creator is connected.")).not.toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Manage creators" });
    expect(link).toHaveAttribute("href", "/creators");
    expect(link).toHaveAttribute("data-oi-control", "shell#manage-creators");
    expect(made.size).toBe(0);
  });

  it("no Fanvue creator at all: the not-connected line", async () => {
    accounts = [OF];
    await openRoute();
    expect(screen.getByText("No Fanvue creator is connected.")).toBeInTheDocument();
    expect(screen.queryByText("Reconnect Fanvue")).not.toBeInTheDocument();
  });

  it("no creator and /creators denied: the no-permission line", async () => {
    accounts = [OF];
    granted = new Set();
    await openRoute();
    expect(screen.getByText(/don't have permission for this page/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Manage creators" })).not.toBeInTheDocument();
  });

  it("lists only live Fanvue creators, with no All creators option", async () => {
    await openRoute();
    await userEvent.click(screen.getByRole("combobox", { name: "Creator" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Creator A", "Creator B"]);
    expect(screen.queryByRole("option", { name: /All creators/ })).not.toBeInTheDocument();
  });

  it.each([
    ["no ?creator=", "/fanvue-manager/home"],
    ["an unknown ?creator=", "/fanvue-manager/home?creator=nope"],
    ["an OnlyFans ?creator=", "/fanvue-manager/home?creator=of-1"],
  ])("%s shows the first live Fanvue creator", async (_, url) => {
    await openRoute(url);
    await within(identity()).findByText("Serena Holt");
    expect(screen.getByRole("combobox", { name: "Creator" })).toHaveTextContent("Creator A");
    expect(made.has("fv-a")).toBe(true);
    expect(made.has("of-1")).toBe(false);
  });

  it.each([true, false])("opens a legacy chat link only for one candidate (%s)", async (single) => {
    accounts = single ? [OF, A] : [OF, A, B];
    if (single) {
      vi.mocked(fetch).mockImplementation((input, init) => {
        const url = input instanceof Request ? input.url : String(input);
        return url.endsWith("/mark-as-read") ? Promise.resolve(Response.json({ success: true })) : ai.fetch(input, init);
      });
    }
    await openRoute("/fanvue-manager/messages?chat=700000000000001");
    await screen.findByRole("region", { name: "Chats" });
    if (single) await waitFor(() => expect(reads("fv-a").messages).toHaveBeenCalled());
    else expect(reads("fv-a").messages).not.toHaveBeenCalled();
  });

  it("never opens or marks read a legacy chat link while another Fanvue creator's Cell is still pending", async () => {
    const pending = { ...B, has_session: undefined, rosterPending: true } as AccountMeta;
    accounts = [OF, A, pending];
    await openRoute("/fanvue-manager/messages?chat=700000000000001");
    await screen.findByRole("region", { name: "Chats" });
    await waitFor(() => expect(reads("fv-a").chats).toHaveBeenCalled());
    expect(reads("fv-a").messages).not.toHaveBeenCalled();
    const urls = vi.mocked(fetch).mock.calls.map(([input]) => input instanceof Request ? input.url : String(input));
    expect(urls.filter((u) => u.endsWith("/mark-as-read"))).toEqual([]);
  });

  it("never opens or marks read a legacy chat link from a cached one-creator roster while the roster refetches", async () => {
    accounts = [OF, A];
    rosterFetching = true;
    try {
      await openRoute("/fanvue-manager/messages?chat=700000000000001");
      await screen.findByRole("region", { name: "Chats" });
      await waitFor(() => expect(reads("fv-a").chats).toHaveBeenCalled());
      expect(reads("fv-a").messages).not.toHaveBeenCalled();
      const urls = vi.mocked(fetch).mock.calls.map(([input]) => input instanceof Request ? input.url : String(input));
      expect(urls.filter((u) => u.endsWith("/mark-as-read"))).toEqual([]);
    } finally {
      rosterFetching = false;
    }
  });

  it("keeps a chat deep link scoped when its creator is unavailable", async () => {
    accounts = [OF, A, { ...B, session_dead_at: "2026-11-29T04:00:00Z" }];
    await openRoute("/fanvue-manager/messages?creator=fv-b&chat=700000000000001");
    expect(await screen.findByText(/needs to be linked again/)).toBeInTheDocument();
    expect(made.size).toBe(0);
  });

  it("picking B swaps the header and every read to B, nothing of A left, scope untouched", async () => {
    tweaks["fv-b"] = {
      me: async () => ({ name: "Fixture Bea", username: "fixture_bea" }),
      notifications: async () => ({ list: [{ id: 700000000600099, type: "tip", isRead: false, user: { id: 700000000000099, name: "Fixture Bea Fan" } }] }),
    };
    await openRoute();
    expect(await screen.findByText("Marcus D. sent a tip")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("combobox", { name: "Creator" }));
    await userEvent.click(screen.getByRole("option", { name: /Creator B/ }));
    expect(await screen.findByText("Fixture Bea Fan sent a tip")).toBeInTheDocument();
    expect(within(identity()).getByText("Fixture Bea")).toBeInTheDocument();
    expect(screen.queryByText("Marcus D. sent a tip")).not.toBeInTheDocument();
    expect(screen.queryByText("Serena Holt")).not.toBeInTheDocument();
    expect(nav.replace).toHaveBeenCalledWith("/fanvue-manager/home?creator=fv-b", { scroll: false });
    expect(reads("fv-b").payoutStats).toHaveBeenCalled();
    expect(useScope).not.toHaveBeenCalled();
  });

  it("a history change while mounted follows the URL, past a picker pick", async () => {
    tweaks["fv-b"] = {
      me: async () => ({ name: "Fixture Bea", username: "fixture_bea" }),
      notifications: async () => ({ list: [{ id: 700000000600099, type: "tip", isRead: false, user: { id: 700000000000099, name: "Fixture Bea Fan" } }] }),
    };
    await openRoute();
    expect(await screen.findByText("Marcus D. sent a tip")).toBeInTheDocument();
    act(() => nav.go("pushState")("/fanvue-manager/home?creator=fv-b"));
    expect(await screen.findByText("Fixture Bea Fan sent a tip")).toBeInTheDocument();
    expect(within(identity()).getByText("Fixture Bea")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Creator" })).toHaveTextContent("Creator B");
    expect(screen.queryByText("Marcus D. sent a tip")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("combobox", { name: "Creator" }));
    await userEvent.click(screen.getByRole("option", { name: /Creator A/ }));
    expect(await screen.findByText("Marcus D. sent a tip")).toBeInTheDocument();
    act(() => nav.go("pushState")("/fanvue-manager/home?creator=fv-b"));
    expect(await screen.findByText("Fixture Bea Fan sent a tip")).toBeInTheDocument();
    expect(within(identity()).getByText("Fixture Bea")).toBeInTheDocument();
    expect(screen.queryByText("Marcus D. sent a tip")).not.toBeInTheDocument();
    expect(screen.queryByText("Serena Holt")).not.toBeInTheDocument();
  });

  it("under the fixture knob the one candidate is the Serena Holt", async () => {
    vi.stubEnv("NEXT_PUBLIC_FANVUE_FIXTURES", "1");
    accounts = [OF];
    await openRoute();
    expect(await within(identity()).findByText("Serena Holt")).toBeInTheDocument();
    expect([...made.keys()]).toEqual([FIXTURE_ACCOUNT_ID]);
  });

  it("?creator= naming B opens B", async () => {
    await openRoute("/fanvue-manager/home?creator=fv-b");
    await within(identity()).findByText("Serena Holt");
    expect(made.has("fv-b")).toBe(true);
    expect(made.has("fv-a")).toBe(false);
  });
});

describe("header identity", () => {
  it("shows the avatar through /img, the name and the @handle", async () => {
    await openRoute();
    expect(await within(identity()).findByText("Serena Holt")).toBeInTheDocument();
    expect(within(identity()).getByText("@serenaholt")).toBeInTheDocument();
    const img = identity().querySelector("img")!;
    expect(img.getAttribute("src")).toMatch(/^\/img\?/);
    expect(img.getAttribute("src")).toContain("account_id=fv-a");
  });

  it("a skeleton while /users/me loads", async () => {
    overrides["fv-a"] = { me: "loading" };
    await openRoute();
    expect(identity().querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("falls back to the nickname and initials when /users/me fails", async () => {
    overrides["fv-a"] = { me: "error" };
    await openRoute();
    expect(await within(identity()).findByText("Creator A")).toBeInTheDocument();
    expect(within(identity()).getByText("CA")).toBeInTheDocument();
    expect(identity().querySelector("img")).toBeNull();
  });
});

describe("Home", () => {
  it("loaded: identity card, the 7-day earnings card and the latest notifications with the unread count", async () => {
    await openRoute();
    expect(await within(card("Earnings")).findByText("$307.82")).toBeInTheDocument();
    expect(within(card("Profile")).getByText("Serena Holt")).toBeInTheDocument();
    expect(within(card("Profile")).getByText("@serenaholt")).toBeInTheDocument();
    expect(within(card("Notifications")).getByText("Marcus D. sent a tip")).toBeInTheDocument();
    expect(await within(card("Notifications")).findByLabelText("Unread notifications")).toHaveTextContent("6");
    expect(reads("fv-a").payoutStats).toHaveBeenCalledWith({ startDate: "2026-11-24", endDate: "2026-11-30" });
    expect(within(card("Earnings")).queryByText(/sync is paused/)).toBeNull();
  });

  it("home notifications uses inline counts and skips notificationCount", async () => {
    const base = await fixtureFanvueReads().notifications({ limit: 5 });
    const counts = await fixtureFanvueReads().notificationCount();
    tweaks["fv-a"] = { notifications: async () => ({ ...base, counts }) };
    await openRoute();
    expect(await within(card("Notifications")).findByLabelText("Unread notifications")).toHaveTextContent(String(counts.all));
    expect(reads("fv-a").notifications).toHaveBeenCalledWith({ limit: 5, include_counts: 1 });
    expect(reads("fv-a").notificationCount).not.toHaveBeenCalled();
  });

  it("a paused earnings feed for this Creator says so on the earnings card", async () => {
    const h = await fixtureFanvueReads().ingestHealth();
    const until = new Date(Date.now() + 30 * 60_000).toISOString().slice(0, -1);
    tweaks = { "fv-a": { ingestHealth: async () => ({ ...h, accounts: [{ ...h.accounts[0], account_id: "fv-a", current_status: "paused", paused_until: until }] }) } };
    await openRoute();
    expect(await within(card("Earnings")).findByText("Fanvue sales sync is paused. Retrying in 30 min.")).toBeInTheDocument();
    expect(within(card("Earnings")).getByText("$307.82")).toBeInTheDocument();
  });

  it.each([
    ["a named fan", { id: 700000000600001, type: "subscribed", user: { id: 700000000000002, name: "Owen K." } }, "Owen K. subscribed"],
    ["a handle only", { id: 700000000600002, type: "purchases", user: { id: 700000000000003, username: "theo_uk" } }, "theo_uk made a purchase"],
    ["no fan and an unknown type", { id: 700000000600003, type: "promotion" }, "A fan sent a notification"],
    ["an OF message event Fanvue never sends", { id: 700000000600004, type: "message" }, "A fan sent a notification"],
  ])("a notification line is built from its type and fan: %s", (_k, n, want) => {
    expect(noticeLine(n)).toBe(want);
  });

  it("a Z+ms time and its +00:00 twin render the same", async () => {
    tweaks["fv-a"] = {
      notifications: async () => ({ list: [
        { id: 700000000600001, type: "tip", isRead: false, createdAt: "2026-11-30T19:29:51.723Z" },
        { id: 700000000600002, type: "tip", isRead: true, createdAt: "2026-11-30T19:29:51.723+00:00" },
      ] }),
    };
    await openRoute();
    await within(card("Notifications")).findAllByText("A fan sent a tip");
    const [z, offset] = [...card("Notifications").querySelectorAll("time")].map((t) => t.textContent);
    expect(z).toMatch(/\d/);
    expect(z).not.toMatch(/Invalid/);
    expect(offset).toBe(z);
  });

  it("the period switch re-reads the last 30 days", async () => {
    await openRoute();
    await within(card("Earnings")).findByText("$307.82");
    await userEvent.click(screen.getByRole("radio", { name: "30 days" }));
    await waitFor(() => expect(reads("fv-a").payoutStats).toHaveBeenLastCalledWith({ startDate: "2026-11-01", endDate: "2026-11-30" }));
    expect(screen.getByRole("radio", { name: "30 days" })).toHaveAttribute("aria-checked", "true");
  });

  it("a skeleton while a section loads", async () => {
    overrides["fv-a"] = { payoutStats: "loading", notifications: "loading" };
    await openRoute();
    await within(card("Profile")).findByText("@serenaholt");
    expect(card("Earnings").querySelector("[data-loading]")).toBeInTheDocument();
    expect(card("Notifications").querySelector("[data-loading]")).toBeInTheDocument();
  });

  it("each empty section shows its own line", async () => {
    overrides["fv-a"] = { me: "empty", payoutStats: "empty", notifications: "empty" };
    await openRoute();
    expect(await screen.findByText("No earnings in this period.")).toBeInTheDocument();
    expect(screen.getByText("No notifications yet.")).toBeInTheDocument();
    expect(screen.getByText("No profile details yet.")).toBeInTheDocument();
  });

  it("a failed read shows the error and Retry reads again without a forced refresh", async () => {
    overrides["fv-a"] = { payoutStats: "error" };
    await openRoute();
    expect(await screen.findByText("Couldn't load earnings.")).toBeInTheDocument();
    const retry = within(card("Earnings")).getByRole("button", { name: "Retry" });
    expect(retry).toHaveAttribute("data-oi-control", "shell#retry");
    expect(reads("fv-a").payoutStats).toHaveBeenCalledTimes(1);
    await userEvent.click(retry);
    await waitFor(() => expect(reads("fv-a").payoutStats).toHaveBeenCalledTimes(2));
    for (const call of reads("fv-a").payoutStats.mock.calls) expect(call).toEqual([{ startDate: "2026-11-24", endDate: "2026-11-30" }]);
    expect(await screen.findByText("Couldn't load earnings.")).toBeInTheDocument();
  });

  it("a read the Official API lacks shows greyed with its reason, and the period control greyed too", async () => {
    overrides["fv-a"] = { payoutStats: { lacks: "payout_history" } };
    await openRoute();
    const lacks = await within(card("Earnings")).findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:payout_history"] > p' });
    expect(lacks.closest("[aria-disabled='true']")).toHaveAttribute("data-oi-reason", "platform_lacks:payout_history");
    const period = card("Earnings").querySelector("[data-oi-control='/home#period']")!;
    expect(period).toHaveAttribute("aria-disabled", "true");
    expect(period).toHaveAttribute("data-oi-reason", "platform_lacks:payout_history");
    await userEvent.click(within(card("Earnings")).getByRole("radio", { name: "30 days" }));
    expect(reads("fv-a").payoutStats).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Couldn't load earnings.")).not.toBeInTheDocument();
  });

  it("an unread count the Official API lacks greys the badge with its reason", async () => {
    overrides["fv-a"] = { notificationCount: { lacks: "notification_count" } };
    await openRoute();
    const badge = await within(card("Notifications")).findByLabelText("Unread notifications");
    expect(badge).toHaveAttribute("data-oi-control", "/home#unread");
    expect(badge).toHaveAttribute("aria-disabled", "true");
    expect(badge).toHaveAttribute("data-oi-reason", "platform_lacks:notification_count");
    expect(badge).not.toHaveTextContent("6");
  });

  it("a failed unread count hides the badge", async () => {
    overrides["fv-a"] = { notificationCount: "error" };
    const { queryClient } = await openRoute();
    await waitFor(() => expect(queryClient.getQueryState(["fanvue-manager", "fv-a", "notificationCount"])?.status).toBe("error"));
    expect(within(card("Notifications")).queryByLabelText("Unread notifications")).not.toBeInTheDocument();
  });

  it("a gone connection replaces the body with the relink panel", async () => {
    overrides["fv-a"] = { notifications: "relink" };
    await openRoute();
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Manage creators" });
    expect(link).toHaveAttribute("href", "/creators");
    expect(screen.queryByRole("heading", { name: "Earnings" })).not.toBeInTheDocument();
    expect(screen.queryByText("Retry")).not.toBeInTheDocument();
    expect(reads("fv-a").notificationCount).not.toHaveBeenCalled();
  });

  it("a failed notifications feed skips notificationCount", async () => {
    overrides["fv-a"] = { notifications: "error" };
    await openRoute();
    expect(await screen.findByText("Couldn't load notifications.")).toBeInTheDocument();
    expect(reads("fv-a").notificationCount).not.toHaveBeenCalled();
    expect(within(card("Notifications")).queryByLabelText("Unread notifications")).not.toBeInTheDocument();
  });

  it("a failed notifications feed hides a stale cached unread badge", async () => {
    overrides["fv-a"] = { notifications: "error" };
    const client = makeTestQueryClient();
    client.setQueryData(["fanvue-manager", "fv-a", "notificationCount"], { all: 6 });
    await openRoute("/fanvue-manager/home", client);
    expect(await screen.findByText("Couldn't load notifications.")).toBeInTheDocument();
    expect(reads("fv-a").notificationCount).not.toHaveBeenCalled();
    expect(within(card("Notifications")).queryByLabelText("Unread notifications")).not.toBeInTheDocument();
  });

  it("a notifications refusal skips notificationCount and greys /home#unread with its reason", async () => {
    overrides["fv-a"] = { notifications: { lacks: "notifications" } };
    await openRoute();
    const badge = await within(card("Notifications")).findByLabelText("Unread notifications");
    expect(badge).toHaveAttribute("data-oi-control", "/home#unread");
    expect(badge).toHaveAttribute("aria-disabled", "true");
    expect(badge).toHaveAttribute("data-oi-reason", "platform_lacks:notifications");
    expect(badge).not.toHaveTextContent("6");
    expect(reads("fv-a").notificationCount).not.toHaveBeenCalled();
  });

  it.each<[string, "error" | { lacks: string }]>([
    ["error", "error"],
    ["refusal", { lacks: "notifications" }],
  ])("a notifications refetch %s after inline counts clears the stale badge without calling notificationCount", async (_, fail) => {
    const base = await fixtureFanvueReads().notifications({ limit: 5 });
    const counts = await fixtureFanvueReads().notificationCount();
    let call = 0;
    tweaks["fv-a"] = {
      notifications: () => (++call === 1 ? Promise.resolve({ ...base, counts }) : fixtureFanvueReads({ notifications: fail }).notifications({ limit: 5 })),
    };
    const { queryClient } = await openRoute();
    expect(await within(card("Notifications")).findByLabelText("Unread notifications")).toHaveTextContent(String(counts.all));
    expect(reads("fv-a").notificationCount).not.toHaveBeenCalled();

    await act(async () => {
      await queryClient.refetchQueries({ queryKey: ["fanvue-manager", "fv-a", "notifications"] });
    });

    if (fail === "error") {
      expect(await within(card("Notifications")).findByText("Couldn't load notifications.")).toBeInTheDocument();
      expect(within(card("Notifications")).queryByLabelText("Unread notifications")).not.toBeInTheDocument();
    } else {
      expect(await within(card("Notifications")).findByText("Fanvue's official API doesn't offer this", { selector: `[data-oi-reason="platform_lacks:${fail.lacks}"] > p` })).toBeInTheDocument();
      const badge = within(card("Notifications")).getByLabelText("Unread notifications");
      expect(badge).toHaveAttribute("data-oi-control", "/home#unread");
      expect(badge).toHaveAttribute("aria-disabled", "true");
      expect(badge).toHaveAttribute("data-oi-reason", `platform_lacks:${fail.lacks}`);
      expect(badge).not.toHaveTextContent(String(counts.all));
    }
    expect(reads("fv-a").notificationCount).not.toHaveBeenCalled();
  });

  it("hides the duplicate header avatar below lg and removes header column gap on smaller screens", async () => {
    await openRoute();
    expect(await within(identity()).findByText("Serena Holt")).toBeInTheDocument();
    expect(identity()).toHaveClass("hidden", "lg:flex");
    expect(screen.getByRole("banner")).toHaveClass("max-lg:gap-x-0");
  });

});
