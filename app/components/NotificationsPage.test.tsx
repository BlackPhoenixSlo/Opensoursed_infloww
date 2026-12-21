import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const { relayGet, relayPost, scope, accounts, router, accountsQ } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  relayPost: vi.fn(async (..._args: unknown[]): Promise<unknown> => ({ counters: { all: 0 } })),
  accountsQ: { isLoading: false },
  router: { push: vi.fn(), back: vi.fn() },
  scope: { accountId: "acc-1" as string | null },
  accounts: [
    { id: "acc-1", nickname: "Creator One" },
    { id: "acc-2", nickname: "Creator Two" },
  ] as { id: string; nickname: string; platform?: string }[],
}));

vi.mock("@/lib/relay", () => ({
  relay: { get: (...args: unknown[]) => relayGet(...args), post: (...args: unknown[]) => relayPost(...args) },
}));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => accounts, useAccounts: () => accountsQ }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => scope }));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/notifications",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { holdLease } from "@/lib/viewLease";
import { NOTIF_CLEARED_EVENT } from "@/lib/notifSettings";
import { NotificationBell } from "./NotificationBell";
import NotificationsPage from "./NotificationsPage";

function renderNotifications(ui: Parameters<typeof renderWithProviders>[0]) {
  const client = makeTestQueryClient();
  client.setQueryData(chatterAccountsQuery.queryKey, accounts.map((a) => ({ account_id: a.id, platform: a.platform })));
  return renderWithProviders(ui, client);
}

const FEED = "/api/of/v2/users/notifications?";

afterEach(() => {
  cleanup();
  relayGet.mockReset();
  router.push.mockReset();
  router.back.mockReset();
  scope.accountId = "acc-1";
  localStorage.clear();
});

const feedReads = () => relayGet.mock.calls
  .filter(([path]) => String(path).startsWith(FEED))
  .map(([path, ctx]) => [String(path), (ctx as { accountId?: string } | undefined)?.accountId]);

const rows = (n: number, from = 0) => Array.from({ length: n }, (_, i) => ({
  id: from + i + 1,
  type: "subscribed",
  text: "subscribed to you",
  createdAt: new Date(Date.UTC(2026, 9, 1) - (from + i) * 60_000).toISOString(),
  user: { id: 9000 + from + i, name: `Fan ${from + i + 1}` },
}));

const WIRED = ["All", "Subscriptions", "Purchases", "Tips", "Comments", "Mentions", "Likes", "Messages"];

async function bellReads(): Promise<string[][]> {
  const release = holdLease("test", accounts.map((a) => a.id));
  renderNotifications(<NotificationBell />);
  await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
  for (const label of WIRED) await userEvent.click(await screen.findByRole("button", { name: label }));
  await screen.findByText("No notifications.");
  const reads = feedReads();
  cleanup();
  release();
  relayGet.mockClear();
  return reads as string[][];
}

async function pageReads(): Promise<string[][]> {
  renderNotifications(<NotificationsPage />);
  for (const label of WIRED) await userEvent.click(screen.getByRole("tab", { name: label }));
  await screen.findByText("No notifications");
  return feedReads() as string[][];
}

describe("NotificationsPage", () => {
  it.each([true, false])("reads the scoped feed outside the active roster (loading: %s)", async (loading) => {
    scope.accountId = "acc-inactive";
    accountsQ.isLoading = loading;
    relayGet.mockResolvedValue({ list: rows(1) });
    try {
      const client = makeTestQueryClient();
      if (!loading) {
        client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: scope.accountId, platform: "onlyfans" }]);
      }
      const { rerender } = renderWithProviders(<NotificationsPage />, client);
      await act(async () => {});
      expect(feedReads()).toEqual([[expect.stringContaining(FEED), "acc-inactive"]]);
      expect(screen.queryByText(/No active sessions/)).toBeNull();
      accountsQ.isLoading = false;
      rerender(<NotificationsPage />);
      expect(await screen.findByText("subscribed to you")).toBeInTheDocument();
    } finally {
      accountsQ.isLoading = false;
    }
  });

  it("shows Back, the title, the OnlyFans notifications section and the eight tabs in Infloww's order", () => {
    relayGet.mockResolvedValue({ list: [] });
    renderNotifications(<NotificationsPage />);

    expect(screen.getByLabelText("Back")).toHaveAttribute("aria-label", "Back");
    expect(screen.getByRole("heading", { level: 1, name: "Notifications" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "OnlyFans notifications" })).toBeInTheDocument();
    expect(within(screen.getByRole("tablist")).getAllByRole("tab").map((t) => t.textContent)).toEqual(
      ["All", "Subscriptions", "Purchases", "Tips", "Comments", "Mentions", "Likes", "Messages"],
    );
    expect(screen.getByRole("tab", { name: "All" })).toHaveAttribute("aria-selected", "true");
  });

  it("Tips tab selects Tips and reads type=tip; gear opens the Notification settings modal", async () => {
    relayGet.mockResolvedValue({ list: [] });
    renderNotifications(<NotificationsPage />);
    await screen.findByText("No notifications");

    const tips = screen.getByRole("tab", { name: "Tips" });
    expect(tips).toBeEnabled();
    await userEvent.click(tips);
    expect(tips).toHaveAttribute("aria-selected", "true");
    expect(feedReads().some(([path]) => String(path).includes("type=tip"))).toBe(true);

    const gear = screen.getByRole("button", { name: "Notification settings" });
    expect(gear).toBeEnabled();
    await userEvent.click(gear);
    const dialog = await screen.findByRole("dialog", { name: "Notification settings" });
    expect(within(dialog).getByRole("checkbox", { name: "Enabled" })).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", { name: "Notification settings" })).toBeNull();
  });

  it.each<[string, string | null, string[]]>([
    ["the scoped Creator", "acc-1", ["acc-1"]],
    ["each Creator under All Creators", null, ["acc-1", "acc-2"]],
  ])("Mark all read sends OF's mark-read once for %s", async (_n, scoped, want) => {
    scope.accountId = scoped;
    relayGet.mockResolvedValue({ list: [] });
    relayPost.mockClear();
    renderNotifications(<NotificationsPage />);
    await screen.findByText("No notifications");
    await userEvent.click(screen.getByRole("button", { name: "Mark all read" }));
    expect(relayPost.mock.calls.map(([p, , ctx]) => [p, (ctx as { accountId: string }).accountId]))
      .toEqual(want.map((aid) => ["/api/of/v2/users/notifications/read", aid]));
  });

  it.each<[string, boolean, number]>([
    ["every write landed: the arrival badges clear after them", true, 1],
    ["a write failed: they stay, and the page says which share failed", false, 0],
  ])("Mark all read: %s", async (_n, ok, clears) => {
    scope.accountId = null;
    relayGet.mockResolvedValue({ list: [] });
    relayPost.mockReset();
    const cleared = vi.fn();
    let answer!: () => void;
    relayPost.mockImplementation((...args: unknown[]) => new Promise((res, rej) => {
      const { accountId } = args[2] as { accountId: string };
      answer = () => (ok || accountId !== "acc-2" ? res({ counters: { all: 0 } }) : rej(new Error("502")));
      if (accountId === "acc-1") answer();
    }));
    window.addEventListener(NOTIF_CLEARED_EVENT, cleared);
    try {
      renderNotifications(<NotificationsPage />);
      await screen.findByText("No notifications");
      await userEvent.click(screen.getByRole("button", { name: "Mark all read" }));
      await vi.waitFor(() => expect(relayPost).toHaveBeenCalledTimes(2));
      expect(cleared).not.toHaveBeenCalled();
      await act(async () => { answer(); });
      await vi.waitFor(() => expect(screen.getByRole("button", { name: "Mark all read" })).toBeEnabled());
      expect(cleared).toHaveBeenCalledTimes(clears);
      if (!ok) expect(screen.getByRole("status")).toHaveTextContent("1 of 2 Creators failed");
    } finally {
      window.removeEventListener(NOTIF_CLEARED_EVENT, cleared);
    }
  });

  describe("notifications_read Capability", () => {
    const saved = accounts.map((a) => ({ ...a }));
    afterEach(() => { accounts.splice(0, accounts.length, ...saved.map((a) => ({ ...a }))); });

    it("mixed scope: Mark all read writes only the OnlyFans Creator and still clears the arrival badges", async () => {
      accounts[1].platform = "fansly";
      scope.accountId = null;
      relayGet.mockResolvedValue({ list: [] });
      relayPost.mockReset();
      relayPost.mockResolvedValue({ counters: { all: 0 } });
      const cleared = vi.fn();
      window.addEventListener(NOTIF_CLEARED_EVENT, cleared);
      try {
        renderNotifications(<NotificationsPage />);
        await screen.findByText("No notifications");
        await userEvent.click(screen.getByRole("button", { name: "Mark all read" }));
        await vi.waitFor(() => expect(cleared).toHaveBeenCalledTimes(1));
        expect(relayPost.mock.calls.map(([p, , ctx]) => [p, (ctx as { accountId: string }).accountId]))
          .toEqual([["/api/of/v2/users/notifications/read", "acc-1"]]);
        expect(screen.queryByRole("status")).toBeNull();
      } finally {
        window.removeEventListener(NOTIF_CLEARED_EVENT, cleared);
      }
    });

    it.each<[string, string | null]>([["the scoped Fansly Creator", "acc-2"], ["All Creators, every one Fansly", null]])(
      "%s: no Mark all read button", async (_n, scoped) => {
        for (const a of accounts) a.platform = "fansly";
        scope.accountId = scoped;
        relayGet.mockResolvedValue({ list: [] });
        relayPost.mockClear();
        renderNotifications(<NotificationsPage />);
        await screen.findByText("No notifications");
        expect(screen.queryByRole("button", { name: "Mark all read" })).toBeNull();
        expect(relayPost).not.toHaveBeenCalled();
      });
  });

  it("issues the bell's request (path and Creator scope) for every wired tab, for one Creator", async () => {
    relayGet.mockResolvedValue({ list: [] });
    const bell = await bellReads();
    const page = await pageReads();

    expect(page).toContainEqual([`${FEED}limit=20&offset=0`, "acc-1"]);
    expect(page).toContainEqual([`${FEED}limit=20&offset=0&type=commented`, "acc-1"]);
    expect(new Set(page.map((r) => r.join(" ")))).toEqual(new Set(bell.map((r) => r.join(" "))));
  });

  it("issues the bell's request for each active Creator under All Creators", async () => {
    scope.accountId = null;
    relayGet.mockResolvedValue({ list: [] });
    const bell = await bellReads();
    const page = await pageReads();

    expect(page).toContainEqual([`${FEED}limit=20&offset=0&type=favorited`, "acc-2"]);
    expect(new Set(page.map((r) => r.join(" ")))).toEqual(new Set(bell.map((r) => r.join(" "))));
  });

  it("\"Load more\" on a single-type tab reads the next 20 by offset and appends them", async () => {
    relayGet.mockImplementation(async (path: string) =>
      path.includes("type=subscribed")
        ? { list: path.includes("offset=20") ? rows(5, 20) : rows(20) }
        : { list: [] });
    renderNotifications(<NotificationsPage />);
    await screen.findByText("No notifications");
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();

    await userEvent.click(screen.getByRole("tab", { name: "Subscriptions" }));
    expect(await screen.findByText("Fan 20")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Load more" }));

    expect(await screen.findByText("Fan 25")).toBeInTheDocument();
    expect(screen.getByText("Fan 1")).toBeInTheDocument();
    expect(feedReads()).toContainEqual([`${FEED}limit=20&offset=20&type=subscribed`, "acc-1"]);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("\"Load more\" under All Creators reads the next 20 only for a Creator whose last page was full", async () => {
    scope.accountId = null;
    relayGet.mockImplementation(async (path: string, ctx?: { accountId?: string }) => {
      if (!path.includes("type=subscribed")) return { list: [] };
      if (ctx?.accountId === "acc-2") return { list: path.includes("offset=0") ? rows(3, 100) : [] };
      return { list: path.includes("offset=20") ? rows(5, 20) : rows(20) };
    });
    renderNotifications(<NotificationsPage />);
    await userEvent.click(screen.getByRole("tab", { name: "Subscriptions" }));
    expect(await screen.findByText("Fan 101")).toBeInTheDocument();
    expect(await screen.findByText("Fan 20")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Load more" }));

    expect(await screen.findByText("Fan 25")).toBeInTheDocument();
    expect(screen.getByText("Fan 103")).toBeInTheDocument();
    expect(feedReads()).toContainEqual([`${FEED}limit=20&offset=20&type=subscribed`, "acc-1"]);
    expect(feedReads().filter(([path, aid]) => aid === "acc-2" && String(path).includes("offset=20"))).toEqual([]);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("shows the error state when the feed fails, and Retry reads the feed again", async () => {
    relayGet.mockRejectedValue(new Error("Relay unreachable"));
    renderNotifications(<NotificationsPage />);
    expect(await screen.findByText("Relay unreachable")).toBeInTheDocument();

    relayGet.mockResolvedValue({ list: rows(1) });
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Fan 1")).toBeInTheDocument();
  });

  it.each(["acc-1", null])("shows the capability note for Privacy-only scope %s", (accountId) => {
    scope.accountId = accountId;
    accounts.forEach((a) => { a.platform = "privacy"; });
    try {
      renderNotifications(<NotificationsPage />);
      expect(screen.getByText("privacy.com.br has no notifications feed.")).toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "Manage creators" })).toBeNull();
      expect(feedReads()).toEqual([]);
    } finally {
      accounts.forEach((a) => { delete a.platform; });
    }
  });

  it("shows the no-session state, with a link to Manage creators, when no Creator has a session", () => {
    scope.accountId = null;
    accounts.splice(0, accounts.length);
    try {
      renderNotifications(<NotificationsPage />);
      expect(screen.getByText("No active sessions. Capture one in Manage creators to see notifications.")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "Manage creators" })).toHaveAttribute("href", "/creators");
      expect(relayGet).not.toHaveBeenCalled();
    } finally {
      accounts.push({ id: "acc-1", nickname: "Creator One" }, { id: "acc-2", nickname: "Creator Two" });
    }
  });

  it("while the Creators load: the rows' placeholder bars, not the no-session state", () => {
    scope.accountId = null;
    accounts.splice(0, accounts.length);
    accountsQ.isLoading = true;
    try {
      renderNotifications(<NotificationsPage />);
      expect(screen.queryByText(/No active sessions/)).toBeNull();
      expect(screen.getByRole("status", { name: "Loading notifications" }).querySelectorAll("[data-loading]").length).toBe(3);
    } finally {
      accountsQ.isLoading = false;
      accounts.push({ id: "acc-1", nickname: "Creator One" }, { id: "acc-2", nickname: "Creator Two" });
    }
  });

  it("Back goes back in history, or to / when the page has no history", async () => {
    relayGet.mockResolvedValue({ list: [] });
    const historyLength = (n: number) =>
      Object.defineProperty(window.history, "length", { configurable: true, get: () => n });
    try {
      renderNotifications(<NotificationsPage />);
      historyLength(3);
      await userEvent.click(screen.getByLabelText("Back"));
      expect(router.back).toHaveBeenCalledTimes(1);
      expect(router.push).not.toHaveBeenCalled();

      historyLength(1);
      await userEvent.click(screen.getByLabelText("Back"));
      expect(router.push).toHaveBeenCalledWith("/");
      expect(router.back).toHaveBeenCalledTimes(1);
    } finally {
      delete (window.history as { length?: number }).length;
    }
  });

  it("shows Inbox N on split Creator rows and hides it on unsplit", async () => {
    let groupCount = 2;
    relayGet.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/split-inbox")) {
        return { account_id: "acc-1", config: { group_count: groupCount, assignments: groupCount > 1 ? { 9000: 2 } : {} } };
      }
      return { list: rows(1) };
    });
    const first = renderNotifications(<NotificationsPage />);
    expect(await screen.findByText("Inbox 2")).toHaveAttribute("data-inbox-group", "2");
    first.unmount();

    groupCount = 1;
    renderNotifications(<NotificationsPage />);
    await screen.findByText("Fan 1");
    expect(screen.queryByText(/^Inbox \d+$/)).toBeNull();
  });

  it("does not repeat the fan name when text already starts with it", async () => {
    relayGet.mockResolvedValue({
      list: [{
        id: 11, type: "tip", createdAt: new Date(Date.UTC(2026, 9, 1)).toISOString(),
        text: "Quartz Pilot sent you a $5.00 tip",
        user: { id: 9011, name: "Quartz Pilot" },
      }],
    });
    renderNotifications(<NotificationsPage />);
    expect(await screen.findByText("sent you a $5.00 tip")).toBeInTheDocument();
    expect(screen.getByText("Quartz Pilot")).toBeInTheDocument();
  });
});
