import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";

const { relayGet, relayPost } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  relayPost: vi.fn(async (..._args: unknown[]): Promise<unknown> => ({ counters: { all: 0 } })),
}));

vi.mock("@/lib/relay", () => ({
  relay: { get: (...args: unknown[]) => relayGet(...args), post: (...args: unknown[]) => relayPost(...args) },
}));
type Acc = { id: string; nickname: string; session_dead_at?: string; platform?: string };
const ONE: Acc[] = [{ id: "acc-1", nickname: "Creator One" }];
const scope = vi.hoisted(() => ({ accountId: "acc-1" as string | null, accounts: [] as Acc[], rosterSuccess: true }));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => scope.accounts, useAccounts: () => ({ isSuccess: scope.rosterSuccess, data: { accounts: scope.accounts } }) }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: scope.accountId }) }));
const wp = vi.hoisted(() => {
  const state = { id: null as string | null, failed: null as string | null };
  return {
    state,
    supported: true,
    ios: false,
    subscribePush: vi.fn(async () => { state.id = "sub-1"; return "sub-1"; }),
    unsubscribePush: vi.fn(async () => { state.id = null; }),
    showLocalNotification: vi.fn(async () => undefined),
    testPush: vi.fn(async (): Promise<TestPushResult> => ({ status: 201, reason: "accepted" })),
  };
});
const fieldMounts = vi.hoisted(() => [] as { name: string; initialText?: string }[]);
vi.mock("./NotificationQuickReply", async () => {
  const { useEffect, useState } = await import("react");
  return {
    QuickReplyField: ({ name, initialText = "", trailing }: { name: string; initialText?: string; trailing?: ReactNode }) => {
      const [text, setText] = useState(initialText);
      useEffect(() => { fieldMounts.push({ name, initialText }); }, [name, initialText]);
      return <><input aria-label={`Reply to ${name}`} data-armed value={text} onChange={(e) => setText(e.target.value)} />{trailing}</>;
    },
    EmojiPickerButton: () => null,
  };
});
vi.mock("@/lib/webPush", () => ({
  pushSupported: () => wp.supported,
  iosTab: () => wp.ios,
  pushPermission: () => (typeof Notification === "undefined" ? null : Notification.permission),
  subscribePush: wp.subscribePush,
  unsubscribePush: wp.unsubscribePush,
  showLocalNotification: wp.showLocalNotification,
  testPush: wp.testPush,
  usePushState: () => ({ ...wp.state }),
  isPushLive: () => false,
  why: (e: unknown) => (e instanceof Error ? e.message : String(e)),
}));

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import type { FilterId } from "@/lib/notifSettings";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import type { TestPushResult } from "@/lib/webPush";
import { dmArrival, mirrorNotification, oneTip, pingNotification, purchaseArrival, toastArrival } from "./toastStore";
import {
  DEFAULT_NOTIF_SETTINGS, NOTIF_CLEARED_EVENT, appendNotifHistory, clearNotifHistory, dispatchNotifArrived, markNotifHistoryResponded, writeNotifFilterId,
} from "@/lib/notifSettings";

function renderBell(ui: Parameters<typeof renderWithProviders>[0], client = makeTestQueryClient()) {
  client.setQueryData(chatterAccountsQuery.queryKey, scope.accounts.map((a) => ({ account_id: a.id, platform: a.platform ?? "onlyfans" })));
  return renderWithProviders(ui, client);
}
import { bellPanelMod } from "@/components/shell/shellChunks";
import { IDLE_TIMEOUT_MS, idlePreloader, INITIAL_SETTLE_MS } from "@/lib/idlePreload";
import { armRead, resetReadGate } from "@/lib/ofReadGate";
import { NotificationBell } from "./NotificationBell";
import { ProRow } from "./NotificationProRow";
import { DENIED_MSG, IOS_TAB_MSG } from "./OsPingSettings";

beforeEach(() => {
  scope.accountId = "acc-1";
  scope.accounts = ONE;
  resetReadGate();
  armRead("acc-1");
});

afterEach(() => {
  cleanup();
  fieldMounts.length = 0;
  relayGet.mockReset();
  localStorage.clear();
  clearNotifHistory();
  vi.clearAllMocks();
  Object.assign(wp.state, { id: null, failed: null });
  wp.supported = true;
  wp.ios = false;
});

describe("NotificationBell (top bar)", () => {
  it.each(["topbar", "messages-pro"])("shows why the scoped Creator has no feed in %s", async (variant) => {
    scope.accounts = [{ ...ONE[0], platform: "privacy" }];
    renderBell(variant === "messages-pro"
      ? <NotificationBell variant="messages-pro" classNames={{ button: "", icon: "", badge: "", panel: "" }} />
      : <NotificationBell />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));

    expect(await screen.findByText("privacy.com.br has no notifications feed.")).toBeInTheDocument();
    expect(relayGet).not.toHaveBeenCalled();
  });

  it("opens its panel on click, and the panel's \"See all\" links to /notifications", async () => {
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell />);
    expect(screen.queryByRole("link", { name: "See all" })).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));

    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See all" })).toHaveAttribute("href", "/notifications");
  });

  it("a Creator not armed yet: nothing read while closed; opening reads it once, a reopen serves the cache", async () => {
    resetReadGate();
    relayGet.mockResolvedValue({ list: [] });
    const user = userEvent.setup();
    renderBell(<NotificationBell />);
    expect(relayGet).not.toHaveBeenCalled();
    const bell = screen.getByRole("button", { name: "Notifications" });

    await user.click(bell);
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
    const reads = () => relayGet.mock.calls.filter(([p]) => String(p).startsWith("/api/of/v2/users/notifications")).length;
    expect(reads()).toBe(1);

    await user.click(bell);
    await user.click(bell);
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
    expect(reads()).toBe(1);
  });

  it("badges arrivals while closed, and each open clears it and sends the cleared event once", async () => {
    relayGet.mockResolvedValue({ list: [] });
    const cleared = vi.fn();
    window.addEventListener(NOTIF_CLEARED_EVENT, cleared);
    try {
      const user = userEvent.setup();
      const { rerender } = renderBell(<NotificationBell />);
      act(() => { dispatchNotifArrived(null, "acc-1"); dispatchNotifArrived(null, "acc-1"); });
      expect(screen.getByTestId("bell-count")).toHaveTextContent("2");

      const bell = screen.getByRole("button", { name: "Notifications" });
      await user.click(bell);
      expect(screen.queryByTestId("bell-count")).toBeNull();
      act(() => { dispatchNotifArrived(null, "acc-1"); });
      rerender(<NotificationBell />);
      expect(screen.queryByTestId("bell-count")).toBeNull();
      expect(cleared).toHaveBeenCalledTimes(1);

      await user.click(bell);
      expect(cleared).toHaveBeenCalledTimes(1);
      await user.click(bell);
      expect(cleared).toHaveBeenCalledTimes(2);
    } finally {
      window.removeEventListener(NOTIF_CLEARED_EVENT, cleared);
    }
  });

  it("a row opens the Fan as a Fan tab in the Messages Pro window, not a browser tab", async () => {
    relayGet.mockResolvedValue({ list: [] });
    appendNotifHistory({
      id: "m9", accountId: "acc-1", type: "message", typeKey: "message",
      user: { id: 9, name: "Ann Lee" }, text: "hi there", createdAt: new Date().toISOString(),
    });
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    try {
      renderBell(<NotificationBell />);
      await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
      const row = (await screen.findByText("hi there")).closest("a")!;
      expect(row).toHaveAttribute("href", "/messages-pro/acc-1/9?fanTab=Ann+Lee");
      expect(row).not.toHaveAttribute("target");

      await userEvent.click(row);
      expect(open).toHaveBeenCalledWith("", "messages-pro", expect.any(String));
    } finally {
      open.mockRestore();
    }
  });
});

describe("NotificationBell (Messages Pro)", () => {
  const PRO = { button: "", icon: "", badge: "", panel: "" };
  const pill = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}`) });
  const listReads = () => relayGet.mock.calls.map(([p]) => String(p)).filter((p) => p.startsWith("/api/of/v2/users/notifications?"));

  it("opens its signed-off panel with no \"See all\"", async () => {
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);

    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));

    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "See all" })).toBeNull();
    expect(screen.queryByRole("tab")).toBeNull();
  });

  it("four pills, Subscriptions first and on; OnlyFans reads every type", async () => {
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("No notifications.");

    const dialog = screen.getByRole("dialog", { name: "Notifications" });
    const pills = [...dialog.querySelectorAll("button[aria-pressed]")].map((b) => b.textContent);
    expect(pills).toEqual(["Subscriptions", "Tips", "Purchases", "OnlyFans"]);
    expect(pill("Subscriptions")).toHaveAttribute("aria-pressed", "true");
    expect(listReads().at(-1)).toContain("type=subscribed");

    await userEvent.click(pill("OnlyFans"));
    await waitFor(() => expect(listReads().at(-1)).not.toContain("type="));
  });

  it.each<FilterId>(["tip", "commented"])("opening lands on Subscriptions whatever pill was stored (%s) or shown last", async (stored) => {
    writeNotifFilterId(stored, "pro");
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    const bell = screen.getByRole("button", { name: "Notifications" });
    await userEvent.click(bell);
    expect(pill("Subscriptions")).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(pill("Tips"));
    await userEvent.keyboard("{Escape}");
    await userEvent.click(bell);
    expect(pill("Subscriptions")).toHaveAttribute("aria-pressed", "true");
  });

  it("keeps the top bar filter when changing a Messages Pro pill", async () => {
    writeNotifFilterId("commented", "topbar");
    relayGet.mockResolvedValue({ list: [] });
    const panel = renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(pill("Tips"));
    panel.unmount();

    renderBell(<NotificationBell />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("No notifications.");
    expect(listReads().at(-1)).toContain("type=commented");
  });

  const countsFor = (by: Record<string, Record<string, number>>) => relayGet.mockImplementation(async (path: string, ctx?: { accountId?: string }) =>
    String(path).startsWith("/api/of/v2/users/notifications/count") ? by[ctx?.accountId ?? ""] ?? { all: 0 } : { list: [] });

  it("each pill shows its own unread count from OF's counters, the button the total; per Creator", async () => {
    countsFor({ "acc-1": { all: 22, tip: 21, purchases: 1, subscribed: 0 }, "acc-2": { all: 4, tip: 4, subscribed: 0 } });
    scope.accounts = [...ONE, { id: "acc-2", nickname: "Creator Two" }];
    armRead("acc-2");
    const { rerender } = renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    expect(await screen.findByText("22")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Notifications/ }));
    await screen.findByText("No notifications.");
    expect(pill("Tips")).toHaveTextContent("Tips21");
    expect(pill("Purchases")).toHaveTextContent("Purchases1");
    expect(pill("Subscriptions")).toHaveTextContent(/^Subscriptions$/);
    expect(pill("OnlyFans")).toHaveTextContent("OnlyFans22");

    relayPost.mockResolvedValueOnce({ counters: { all: 4, tip: 4, subscribed: 0 } });
    scope.accountId = "acc-2";
    rerender(<NotificationBell variant="messages-pro" classNames={PRO} />);
    await waitFor(() => expect(pill("Tips")).toHaveTextContent("Tips4"));
    expect(pill("Subscriptions")).toHaveTextContent(/^Subscriptions$/);
    expect(relayPost.mock.calls).toEqual([["/api/of/v2/users/notifications/read?type=subscribed", undefined, { accountId: "acc-2" }]]);
  });

  it("an arrival bumps its pill and the button; showing a pill reads it", async () => {
    countsFor({ "acc-1": { all: 1, purchases: 1, subscribed: 0 } });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    expect(await screen.findByText("1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Notifications/ }));
    await screen.findByText("No notifications.");

    act(() => { dispatchNotifArrived("tip", "acc-1"); dispatchNotifArrived("tip", "acc-1"); dispatchNotifArrived("message", "acc-1"); });
    await waitFor(() => expect(pill("Tips")).toHaveTextContent("Tips2"));
    expect(pill("OnlyFans")).toHaveTextContent("OnlyFans3");
    expect(pill("Purchases")).toHaveTextContent("Purchases1");
    expect(relayPost).not.toHaveBeenCalled();

    await userEvent.click(pill("Tips"));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/api/of/v2/users/notifications/read?type=tip", undefined, { accountId: "acc-1" }));
  });

  it.each(["success", "error"])("Refresh bypasses the relay cache and ignores clicks during a read (%s)", async (outcome) => {
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("No notifications.");
    expect(listReads()).toHaveLength(1);
    expect(listReads()[0]).not.toContain("refresh=");

    let finish!: () => void;
    relayGet.mockImplementation((path: string) => String(path).includes("/notifications?")
      ? new Promise((resolve, reject) => {
        finish = () => outcome === "error" ? reject(new Error("Refresh failed")) : resolve({ list: [] });
      })
      : Promise.resolve({ all: 0 }));
    const refresh = screen.getByRole("button", { name: "Refresh" });
    await userEvent.click(refresh);
    await waitFor(() => expect(listReads()).toHaveLength(2));
    expect(listReads()[1]).toContain("refresh=1");
    expect(refresh).toBeDisabled();
    expect(refresh).toHaveAttribute("aria-busy", "true");
    await userEvent.click(refresh);
    expect(listReads()).toHaveLength(2);

    await act(async () => finish());
    await waitFor(() => expect(refresh).toBeEnabled());
  });

  it("Refresh re-reads the shown list; the gear opens Settings and Back returns", async () => {
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("No notifications.");
    const before = listReads().length;

    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(listReads().length).toBe(before + 1));

    await userEvent.click(screen.getByRole("button", { name: "Notification settings" }));
    expect(await screen.findByRole("checkbox", { name: "OS notification when tab is unfocused" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Back to notifications" }));
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
  });

  it("opening the panel reads no chat: the reply line stays a plain input until touched", async () => {
    const at = new Date().toISOString();
    relayGet.mockImplementation(async (path: string) => String(path).includes("type=tip")
      ? { list: [{ id: 1, type: "tip", createdAt: at, text: "sent you a tip", user: { id: 7, name: "Ann", username: "ann" } }] }
      : { list: [] });
    const onOpenFan = vi.fn(() => "opened" as const);
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} onOpenFan={onOpenFan} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(pill("Tips"));
    const line = await screen.findByLabelText("Reply to Ann");

    expect(fieldMounts).toEqual([]);
    expect(line).not.toHaveAttribute("data-armed");
    expect(relayGet.mock.calls.every(([p]) => !String(p).startsWith("/api/of/v2/chats"))).toBe(true);
    expect(relayGet.mock.calls.every(([p]) =>
      String(p).startsWith("/api/of/v2/users/notifications") || String(p).startsWith("/admin/split-inbox"))).toBe(true);
    expect(screen.getByRole("button", { name: "Send reply to Ann" })).toBeDisabled();

    fireEvent.change(line, { target: { value: "h" } });
    await waitFor(() => expect(fieldMounts).toEqual([{ name: "Ann", initialText: "h" }]));
    expect(screen.getByLabelText("Reply to Ann")).toHaveValue("h");

    await userEvent.click(screen.getByRole("button", { name: "Open chat with Ann" }));
    expect(onOpenFan).toHaveBeenCalledWith({ accountId: "acc-1", fanId: 7, name: "Ann" });
  });

  it("reopening a fresh feed shows a reply made while closed", async () => {
    const at = Date.now() - 60_000;
    relayGet.mockImplementation(async (path: string) => String(path).includes("type=subscribed")
      ? { list: [{ id: 1, type: "subscribed", createdAt: new Date(at).toISOString(), text: "subscribed", user: { id: 7, name: "Ann" } }] }
      : { list: [] });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));

    expect(await screen.findByLabelText("Reply to Ann")).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    await act(async () => markNotifHistoryResponded("acc-1", 7, "Kingsley", at + 1_000));
    const before = listReads().length;
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));

    expect(await screen.findByText("Kingsley responded to the notification")).toBeInTheDocument();
    expect(screen.queryByLabelText("Reply to Ann")).toBeNull();
    expect(listReads()).toHaveLength(before);
  });
});

describe("NotificationBell (OF mark-read)", () => {
  const PRO = { button: "", icon: "", badge: "", panel: "" };
  const READ = "/api/of/v2/users/notifications/read";
  const countSeven = () => relayGet.mockImplementation(async (path: string) =>
    String(path).startsWith("/api/of/v2/users/notifications/count") ? { all: 7 } : { list: [] });
  const posts = () => relayPost.mock.calls.filter(([p]) => String(p).startsWith(READ));
  const button = () => screen.getByRole("button", { name: /^Notifications/ });
  const pill = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}`) });
  const countIs = (c: Record<string, number>, list: unknown[] = []) => relayGet.mockImplementation(async (path: string) =>
    String(path).startsWith("/api/of/v2/users/notifications/count") ? c
      : String(path).includes("type=tip") ? { list } : { list: [] });

  it("Messages Pro: opening reads the shown pill; each pill opened is read once, empty pills send nothing", async () => {
    countIs({ all: 22, subscribed: 21, purchases: 1, tip: 0 });
    relayPost.mockResolvedValueOnce({ counters: { all: 1, subscribed: 0, purchases: 1, tip: 0 } });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    expect(await screen.findByText("22")).toBeInTheDocument();

    await userEvent.click(button());
    await waitFor(() => expect(posts()).toEqual([[`${READ}?type=subscribed`, undefined, { accountId: "acc-1" }]]));
    expect(pill("Subscriptions")).toHaveTextContent(/^Subscriptions$/);
    expect(pill("Purchases")).toHaveTextContent("Purchases1");
    expect(within(button()).getByText("1")).toBeInTheDocument();

    await userEvent.click(pill("Tips"));
    await screen.findByText("No notifications.");
    expect(posts()).toHaveLength(1);

    relayPost.mockResolvedValueOnce({ counters: { all: 0, subscribed: 0, purchases: 0 } });
    await userEvent.click(pill("Purchases"));
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect(posts()[1][0]).toBe(`${READ}?type=purchases`);
    await waitFor(() => expect(within(button()).queryByText("1")).toBeNull());
  });

  it("Messages Pro: a pill opened before the roster loads is read once it does", async () => {
    countIs({ all: 22, subscribed: 21 });
    scope.accounts = [];
    const client = makeTestQueryClient();
    client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "acc-1", platform: "onlyfans" }]);
    renderWithProviders(<NotificationBell variant="messages-pro" classNames={PRO} />, client);
    expect(await screen.findByText("22")).toBeInTheDocument();
    await userEvent.click(button());
    await screen.findByText("No notifications.");
    expect(posts()).toHaveLength(0);

    scope.accounts = ONE;
    await userEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    await waitFor(() => expect(posts()).toEqual([[`${READ}?type=subscribed`, undefined, { accountId: "acc-1" }]]));
  });

  it("Messages Pro: the OnlyFans pill reads everything", async () => {
    countIs({ all: 3, tip: 3, subscribed: 0 });
    relayPost.mockResolvedValueOnce({ counters: { all: 0, tip: 0 } });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    expect(await screen.findByText("3")).toBeInTheDocument();
    await userEvent.click(button());
    await userEvent.click(pill("OnlyFans"));
    await waitFor(() => expect(posts()).toEqual([[READ, undefined, { accountId: "acc-1" }]]));
    await waitFor(() => expect(within(button()).queryByText("3")).toBeNull());
  });

  it("Messages Pro: Tips opened reads its rows, so opening a Fan from it sends nothing more", async () => {
    const at = new Date().toISOString();
    countIs({ all: 3, tip: 3, subscribed: 0 }, [
      { id: 42, type: "tip", isRead: false, createdAt: at, text: "tipped", user: { id: 7, name: "Ann" } },
    ]);
    relayPost.mockResolvedValueOnce({ success: true, counters: { all: 0, tip: 0 } });
    const onOpenFan = vi.fn(() => "opened" as const);
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} onOpenFan={onOpenFan} />);
    expect(await screen.findByText("3")).toBeInTheDocument();
    await userEvent.click(button());
    await userEvent.click(pill("Tips"));

    await waitFor(() => expect(posts()).toEqual([[`${READ}?type=tip`, undefined, { accountId: "acc-1" }]]));
    await userEvent.click(await screen.findByRole("button", { name: "Open chat with Ann" }));
    expect(onOpenFan).toHaveBeenCalledTimes(1);
    expect(posts()).toHaveLength(1);
    expect(pill("Tips")).toHaveTextContent(/^Tips$/);
  });

  it.each(["loading", "failed"])("Messages Pro: counts still %s when the list shows: the shown pill is read anyway", async (how) => {
    relayGet.mockImplementation(async (path: string) => {
      if (!String(path).startsWith("/api/of/v2/users/notifications/count")) return { list: [] };
      return how === "loading" ? new Promise(() => {}) : Promise.reject(new Error("OF 502"));
    });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    await userEvent.click(button());
    await screen.findByText("No notifications.");
    await waitFor(() => expect(posts()).toEqual([[`${READ}?type=subscribed`, undefined, { accountId: "acc-1" }]]));
  });

  it("Messages Pro: a pill OF counts at 0 is not read", async () => {
    countIs({ all: 2, subscribed: 0, tip: 2, purchases: 0 });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    expect(await screen.findByText("2")).toBeInTheDocument();
    await userEvent.click(button());
    await screen.findByText("No notifications.");
    await userEvent.click(pill("Purchases"));
    await screen.findByText("No notifications.");
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(posts()).toHaveLength(0);
  });

  it("Messages Pro: a row arrived unread after its pill was read reads that one notification; a read row sends nothing", async () => {
    const at = new Date().toISOString();
    const ann = { id: 42, type: "tip", isRead: false, createdAt: at, text: "tipped", user: { id: 7, name: "Ann" } };
    const bob = { id: 43, type: "tip", isRead: true, createdAt: at, text: "tipped too", user: { id: 8, name: "Bob" } };
    const cat = { id: 44, type: "tip", isRead: false, createdAt: at, text: "tipped again", user: { id: 9, name: "Cat" } };
    let list: unknown[] = [ann, bob];
    relayGet.mockImplementation(async (path: string) =>
      String(path).startsWith("/api/of/v2/users/notifications/count") ? { all: 1, subscribed: 0, tip: 1, purchases: 0 }
        : String(path).includes("type=tip") ? { list } : { list: [] });
    relayPost.mockResolvedValueOnce({ success: true, counters: { all: 0, subscribed: 0, tip: 0, purchases: 0 } });
    const onOpenFan = vi.fn(() => "opened" as const);
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} onOpenFan={onOpenFan} />);
    expect(await screen.findByText("1")).toBeInTheDocument();
    await userEvent.click(button());
    await userEvent.click(pill("Tips"));
    await waitFor(() => expect(posts()).toEqual([[`${READ}?type=tip`, undefined, { accountId: "acc-1" }]]));

    list = [cat, { ...ann, isRead: true }, bob];
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await userEvent.click(await screen.findByRole("button", { name: "Open chat with Cat" }));
    expect(onOpenFan).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect(posts()[1]).toEqual([`${READ}?id=44`, undefined, { accountId: "acc-1" }]);

    await userEvent.click(screen.getByRole("button", { name: "Open chat with Cat" }));
    await userEvent.click(screen.getByRole("button", { name: "Open chat with Ann" }));
    await userEvent.click(screen.getByRole("button", { name: "Open chat with Bob" }));
    expect(posts()).toHaveLength(2);
  });

  it("marks a scoped OnlyFans list read with a cached roster after a failed refetch", async () => {
    scope.rosterSuccess = false;
    try {
      countSeven();
      renderBell(<NotificationBell />);
      await userEvent.click(button());
      await screen.findByText("No notifications.");
      expect(posts()).toEqual([[READ, undefined, { accountId: "acc-1" }]]);
    } finally {
      scope.rosterSuccess = true;
    }
  });

  it("each open sends one more; none while closed", async () => {
    countSeven();
    renderBell(<NotificationBell />);
    await userEvent.click(button());
    await userEvent.keyboard("{Escape}");
    expect(posts()).toHaveLength(1);
    await userEvent.click(button());
    expect(posts()).toHaveLength(2);
  });

  it("a failed pill read puts OF's count back", async () => {
    countIs({ all: 7, subscribed: 7 });
    relayPost.mockRejectedValueOnce(new Error("502"));
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    expect(await screen.findByText("7")).toBeInTheDocument();
    await userEvent.click(button());
    await waitFor(() => expect(posts()).toHaveLength(1));
    await waitFor(() => expect(pill("Subscriptions")).toHaveTextContent("Subscriptions7"));
    expect(within(button()).getByText("7")).toBeInTheDocument();
  });

  it("a list read that failed sends no mark-read: nothing was shown to be read", async () => {
    relayGet.mockImplementation(async (path: string) => {
      if (String(path).startsWith("/api/of/v2/users/notifications/count")) return { all: 7 };
      throw new Error("OF 502");
    });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    expect(await screen.findByText("7")).toBeInTheDocument();
    await userEvent.click(button());
    await screen.findByText(/OF 502/);
    expect(posts()).toHaveLength(0);
  });

  it("closed while its list is still loading: no mark-read, then or after the list lands (W30-mu #48)", async () => {
    let answer!: (v: unknown) => void;
    relayGet.mockImplementation(async (path: string) => {
      if (String(path).startsWith("/api/of/v2/users/notifications/count")) return { all: 7 };
      return new Promise((r) => { answer = r; });
    });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    expect(await screen.findByText("7")).toBeInTheDocument();
    await userEvent.click(button());
    await waitFor(() => expect(answer).toBeTypeOf("function"));
    await userEvent.keyboard("{Escape}");
    await act(async () => { answer({ list: [] }); });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(posts()).toHaveLength(0);
  });

  it("the top bar opening on Agency sends nothing until the OnlyFans tab shows", async () => {
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell agency={{ unread: 2, settings: null, panel: <p>Agency feed</p> }} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("Agency feed");
    expect(posts()).toHaveLength(0);
    await userEvent.click(screen.getByRole("tab", { name: "OnlyFans" }));
    expect(posts()).toHaveLength(1);
  });

  it.each([
    [["fansly"], "Fansly"], [["fanvue"], "Fanvue"], [["privacy"], "privacy.com.br"], [["onlyfans"], "OnlyFans"], [["onlyfans", "fansly"], "Fans"], [["newsite"], "Unknown platform"],
  ])("Creators on %j: the top bar tab and the Messages Pro pill say %s", async (platforms, name) => {
    scope.accountId = null;
    scope.accounts = platforms.map((platform, i) => ({ id: `acc-${i}`, nickname: `C${i}`, platform }));
    relayGet.mockResolvedValue({ list: [] });
    appendNotifHistory({
      id: "h", accountId: "acc-0", type: "message", typeKey: "message",
      user: { id: 7, name: "Ann" }, text: "hi", createdAt: new Date().toISOString(),
    });
    const { unmount } = renderBell(<NotificationBell agency={{ unread: 0, settings: null, panel: <p>Agency feed</p> }} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByRole("tab", { name })).toBeInTheDocument();
    unmount();
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByRole("button", { name })).toBeInTheDocument();
  });
});

describe("NotificationBell (Messages Pro, All Models)", () => {
  const PRO = { button: "", icon: "", badge: "", panel: "" };
  const READ = "/api/of/v2/users/notifications/read";
  const posted = () => relayPost.mock.calls.filter(([p]) => p === READ)
    .map(([, , ctx]) => (ctx as { accountId: string }).accountId);
  const button = () => screen.getByRole("button", { name: /^Notifications/ });
  const badge = () => button().querySelector("span")?.textContent ?? null;

  const ACCOUNTS: Acc[] = [
    { id: "acc-1", nickname: "One" }, { id: "acc-2", nickname: "Two" }, { id: "acc-3", nickname: "Three" },
    { id: "acc-4", nickname: "Four" }, { id: "acc-dead", nickname: "Dead", session_dead_at: "2026-11-01" },
  ];
  const COUNTS: [string, number][] = [["acc-1", 3], ["acc-2", 0], ["acc-3", 4], ["acc-dead", 9]];

  function setup(accounts: Acc[] = ACCOUNTS, counts: [string, number][] = COUNTS) {
    scope.accountId = null;
    scope.accounts = accounts;
    relayGet.mockResolvedValue({ list: [] });
    const client = makeTestQueryClient();
    for (const [id, n] of counts) client.setQueryData(["of-notif-count", id], n);
    return renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />, client);
  }

  it("drops the scoped count when switching to All Models; opening sends no write", async () => {
    const { rerender } = setup();
    scope.accountId = "acc-1";
    const bell = <NotificationBell variant="messages-pro" classNames={PRO} />;
    rerender(bell);
    expect(badge()).toBe("3");
    scope.accountId = null;
    rerender(<NotificationBell variant="messages-pro" classNames={PRO} />);
    expect(badge()).toBeNull();

    await userEvent.click(button());
    await screen.findByText("No notifications.");
    expect(posted()).toEqual([]);
    expect(relayGet.mock.calls.some(([p]) => String(p).includes("/notifications/count"))).toBe(false);
  });

  it("Mark all read: writes serially to every live Creator, including cached zero", async () => {
    setup();
    const pending: (() => void)[] = [];
    relayPost.mockImplementation(() => new Promise((res) => pending.push(() => res({ counters: { all: 0 } }))));
    await userEvent.click(button());
    await userEvent.click(await screen.findByRole("button", { name: "Mark all read" }));

    const busy = screen.getByRole("button", { name: "Marking…" });
    expect(busy).toBeDisabled();
    await userEvent.click(busy);
    expect(posted()).toEqual(["acc-1"]);

    await act(async () => { pending.shift()!(); });
    expect(posted()).toEqual(["acc-1", "acc-2"]);
    await act(async () => { pending.shift()!(); });
    expect(posted()).toEqual(["acc-1", "acc-2", "acc-3"]);
    await act(async () => { pending.shift()!(); });
    expect(posted()).toEqual(["acc-1", "acc-2", "acc-3", "acc-4"]);
    await act(async () => { pending.shift()!(); });

    await waitFor(() => expect(badge()).toBeNull());
    expect(posted()).toEqual(["acc-1", "acc-2", "acc-3", "acc-4"]);
    expect(await screen.findByRole("button", { name: "Mark all read" })).toBeEnabled();
  });

  it("reports a failed write and continues", async () => {
    setup();
    relayPost.mockImplementation(async (_p, _b, ctx) => {
      if ((ctx as { accountId: string }).accountId === "acc-3") throw new Error("502");
      return { counters: { all: 0 } };
    });
    await userEvent.click(button());
    await userEvent.click(await screen.findByRole("button", { name: "Mark all read" }));

    expect(await screen.findByRole("button", { name: "Mark all read" })).toBeEnabled();
    expect(posted()).toEqual(["acc-1", "acc-2", "acc-3", "acc-4"]);
    expect(screen.getByRole("status")).toHaveTextContent("1 of 4 Creators failed");
  });

  it.each(["fansly", "fanvue"])("a %s Creator: opening sends no mark-read", async (p) => {
    scope.accountId = "acc-f";
    scope.accounts = [{ id: "acc-f", nickname: "Other One", platform: p }];
    armRead("acc-f");
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell variant="messages-pro" classNames={PRO} />);
    await userEvent.click(button());
    await screen.findByText("No notifications.");
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(posted()).toEqual([]);
  });

  it("mixed scope: Refresh reads OnlyFans and Fansly without requesting Privacy", async () => {
    setup([
      { id: "acc-1", nickname: "One" },
      { id: "acc-f", nickname: "Fan", platform: "fansly" },
      { id: "acc-p", nickname: "Privacy", platform: "privacy" },
    ], []);
    const reads = () => relayGet.mock.calls.filter(([path]) => String(path).includes("/notifications?"))
      .map(([, ctx]) => (ctx as { accountId: string }).accountId);
    relayGet.mockImplementation(async (_path, ctx) => {
      if ((ctx as { accountId: string }).accountId === "acc-p") throw new Error("501");
      return { list: [] };
    });
    await userEvent.click(button());
    await screen.findByText("No notifications.");
    expect(reads().sort()).toEqual(["acc-1", "acc-f"]);
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(reads().sort()).toEqual(["acc-1", "acc-1", "acc-f", "acc-f"]));
    expect(screen.queryByText(/501/)).toBeNull();
  });

  it("mixed scope: Mark all read writes only the OnlyFans Creators and reports no failure", async () => {
    setup(
      [
        { id: "acc-1", nickname: "One" },
        { id: "acc-f", nickname: "Fan", platform: "fansly" },
        { id: "acc-p", nickname: "Privacy", platform: "privacy" },
      ],
      [["acc-1", 3], ["acc-f", 5], ["acc-p", 7]],
    );
    relayPost.mockResolvedValue({ counters: { all: 0 } });
    await userEvent.click(button());
    await userEvent.click(await screen.findByRole("button", { name: "Mark all read" }));
    expect(await screen.findByRole("button", { name: "Mark all read" })).toBeEnabled();
    expect(posted()).toEqual(["acc-1"]);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it.each([["fansly", "fansly"], ["fanvue", "fanvue"], ["fansly", "fanvue"]])("%s + %s scope: no Mark all read button", async (a, b) => {
    setup(
      [{ id: "acc-f", nickname: "Fan", platform: a }, { id: "acc-g", nickname: "Gan", platform: b }],
      [["acc-f", 5]],
    );
    await userEvent.click(button());
    await screen.findByText("No notifications.");
    expect(screen.queryByRole("button", { name: "Mark all read" })).toBeNull();
    expect(posted()).toEqual([]);
  });
});

describe("NotificationBell (has responded)", () => {
  it.each(["topbar", "messages-pro"])("keeps a mirrored DM with chat access in %s", async (variant) => {
    scope.accounts = [{ ...ONE[0], platform: "privacy" }];
    appendNotifHistory({
      id: "dm", accountId: "acc-1", type: "message", typeKey: "message",
      user: { id: 7, name: "Ann" }, text: "Mirrored message", createdAt: new Date().toISOString(),
    });
    const onOpenFan = vi.fn();
    renderBell(variant === "messages-pro"
      ? <NotificationBell variant="messages-pro" classNames={{ button: "", icon: "", badge: "", panel: "" }} onOpenFan={onOpenFan} />
      : <NotificationBell />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));

    if (variant === "messages-pro") await userEvent.click(screen.getByRole("button", { name: "privacy.com.br" }));
    expect(await screen.findByText("Mirrored message")).toBeInTheDocument();
    if (variant === "messages-pro") {
      expect(screen.getByRole("textbox", { name: "Reply to Ann" })).toBeInTheDocument();
      await userEvent.click(screen.getByRole("button", { name: "Open chat with Ann" }));
      expect(onOpenFan).toHaveBeenCalledWith({ accountId: "acc-1", fanId: 7, name: "Ann" });
    } else {
      expect(screen.getByRole("link", { name: /Mirrored message/ })).toHaveAttribute("href", expect.stringContaining("7"));
      expect(screen.queryByRole("textbox", { name: "Reply to Ann" })).toBeNull();
    }
    expect(relayGet.mock.calls.filter(([path]) => String(path).startsWith("/api/of/v2/users/notifications?"))).toEqual([]);
  });

  it("shows the latest responder on both relay and history rows for the same Fan", async () => {
    const at = Date.now() - 60_000;
    const createdAt = new Date(at).toISOString();
    const user = { id: 7, name: "Ann" };
    appendNotifHistory({
      id: "history", accountId: "acc-1", type: "subscribed", typeKey: "subscribed",
      user, text: "cached subscription", createdAt,
    });
    markNotifHistoryResponded("acc-1", 7, "First", at + 100);
    markNotifHistoryResponded("acc-1", 7, "Latest", at + 200);
    relayGet.mockResolvedValue({ list: [{ id: "feed", type: "subscribed", user, text: "relay subscription", createdAt }] });
    renderBell(<NotificationBell variant="messages-pro" classNames={{ button: "", icon: "", badge: "", panel: "" }} />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));

    expect(await screen.findAllByText("Latest responded to the notification")).toHaveLength(2);
    expect(screen.queryByText("First responded to the notification")).toBeNull();
  });

  it("only shows responded on message rows in the top bar", async () => {
    const createdAt = new Date().toISOString();
    for (const [typeKey, respondedBy] of [["message", "Kim"], ["tip", "Pat"]] as const) {
      appendNotifHistory({
        id: typeKey, accountId: "acc-1", type: typeKey, typeKey,
        user: { id: 7, name: "Ann" }, text: typeKey + " history", createdAt, respondedBy,
      });
    }
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("Kim")).toBeInTheDocument();
    expect(screen.getByText("tip history")).toBeInTheDocument();
    expect(screen.queryByText("Pat")).toBeNull();
  });

  it("swaps the reply line for \"<who> responded\" on the answered fan's rows only", async () => {
    relayGet.mockResolvedValue({ list: [] });
    const at = new Date().toISOString();
    for (const [id, fan] of [["m1", 7], ["m2", 8]] as const) {
      appendNotifHistory({
        id, accountId: "acc-1", type: "message", typeKey: "message",
        user: { id: fan, name: `Fan ${fan}` }, text: "hi", createdAt: at,
      });
    }
    markNotifHistoryResponded("acc-1", 7, "Kingsley");
    renderBell(
      <NotificationBell variant="messages-pro" classNames={{ button: "", icon: "", badge: "", panel: "" }} />,
    );

    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(screen.getByRole("button", { name: /^OnlyFans/ }));

    expect(await screen.findByText("Kingsley responded to the notification")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Send reply to Fan 8" })).toHaveLength(1);
    expect(screen.getByLabelText("Reply to Fan 8")).toBeInTheDocument();
  });
});

describe("NotificationBell (quick reply)", () => {
  it("a row whose props move to another Fan (an id-less row arrived above) never carries the typed line over", async () => {
    const msg = (fan: number) => ({ type: "tip", user: { id: fan, name: `Fan ${fan}` }, text: "hi" });
    const { rerender } = renderBell(<ProRow n={msg(7)} accountId="acc-1" accountLabel={null} />);
    await userEvent.type(screen.getByLabelText("Reply to Fan 7"), "for seven");
    await waitFor(() => expect(screen.getByLabelText("Reply to Fan 7")).toHaveAttribute("data-armed"));
    rerender(<ProRow n={msg(8)} accountId="acc-1" accountLabel={null} />);
    const other = screen.queryByLabelText("Reply to Fan 8") as HTMLInputElement | null;
    expect(other?.value ?? "").toBe("");
  });
});

describe("NotificationBell (Agency pane)", () => {
  it("closes when an Agency row's in-app link is followed", async () => {
    relayGet.mockResolvedValue({ list: [] });
    renderBell(
      <NotificationBell agency={{ unread: 1, settings: null, panel: <a href="/creators?relink=browserbase" onClick={(e) => e.preventDefault()}>Zoe needs a 2FA code</a> }} />,
    );

    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(await screen.findByRole("link", { name: "Zoe needs a 2FA code" }));

    expect(screen.queryByRole("link", { name: "Zoe needs a 2FA code" })).toBeNull();
  });

  it("OnlyFans arrivals while the panel shows the Agency tab badge the bell once it closes; on the OnlyFans tab they don't", async () => {
    relayGet.mockResolvedValue({ list: [] });
    const user = userEvent.setup();
    renderBell(<NotificationBell agency={{ unread: 2, settings: null, panel: <p>Agency feed</p> }} />);
    expect(await screen.findByTestId("bell-count")).toHaveTextContent("2");

    await user.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("Agency feed")).toBeInTheDocument();
    act(() => { dispatchNotifArrived(null, "acc-1"); });
    await user.keyboard("{Escape}");
    expect(screen.queryByText("Agency feed")).toBeNull();
    expect(screen.getByTestId("bell-count")).toHaveTextContent("3");

    await user.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
    act(() => { dispatchNotifArrived(null, "acc-1"); });
    await user.keyboard("{Escape}");
    expect(screen.getByTestId("bell-count")).toHaveTextContent("2");
  });

  it("the Agency tab going away while it is shown puts the OnlyFans list on screen", async () => {
    relayGet.mockResolvedValue({ list: [] });
    const user = userEvent.setup();
    const { rerender } = renderBell(<NotificationBell agency={{ unread: 2, settings: null, panel: <p>Agency feed</p> }} />);
    await user.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("Agency feed")).toBeInTheDocument();

    rerender(<NotificationBell />);
    expect(screen.queryByText("Agency feed")).toBeNull();
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
  });
});

describe("NotificationBell (OS notifications: Web Push)", () => {
  async function openSettings() {
    relayGet.mockResolvedValue({ list: [] });
    const user = userEvent.setup();
    renderBell(<NotificationBell />);
    await user.click(screen.getByRole("button", { name: "Notifications" }));
    await user.click(await screen.findByRole("tab", { name: "Settings" }));
    return user;
  }

  it("Test with push: subscribes from the tap, shows through the service worker, then offers the delayed push", async () => {
    vi.stubGlobal("Notification", Object.assign(vi.fn(), { permission: "default", requestPermission: vi.fn() }));
    try {
      const user = await openSettings();
      await user.click(screen.getByRole("button", { name: "Test" }));

      expect(await screen.findByText(/✓ Push on: lock screen alerts active/)).toBeInTheDocument();
      expect(wp.subscribePush).toHaveBeenCalledTimes(1);
      expect(Notification.requestPermission).not.toHaveBeenCalled();
      expect(wp.showLocalNotification).toHaveBeenCalledWith("Inflowwww test", expect.objectContaining({ tag: "chatterly-test" }));
      expect(Notification).not.toHaveBeenCalled();

      await user.click(screen.getByRole("button", { name: "Send push in 8 s, lock your phone" }));
      expect(wp.testPush).toHaveBeenCalledWith(8);
      expect(await screen.findByText(/Push in 8 s: lock your phone now/)).toBeInTheDocument();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("Send answered with status null: the relay's reason shows", async () => {
    vi.stubGlobal("Notification", Object.assign(vi.fn(), { permission: "default", requestPermission: vi.fn() }));
    wp.testPush.mockResolvedValueOnce({ status: null, reason: "subscription gone" });
    try {
      const user = await openSettings();
      await user.click(screen.getByRole("button", { name: "Test" }));
      await user.click(await screen.findByRole("button", { name: "Send push in 8 s, lock your phone" }));
      expect(await screen.findByText("✗ push not sent: subscription gone")).toBeInTheDocument();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("Test when push fails: the relay's reason, alerts only while open", async () => {
    vi.stubGlobal("Notification", Object.assign(vi.fn(), { permission: "default" }));
    wp.subscribePush.mockRejectedValueOnce(new Error("push disabled: no VAPID subject"));
    try {
      const user = await openSettings();
      await user.click(screen.getByRole("button", { name: "Test" }));
      expect(await screen.findByText("✗ push unavailable: push disabled: no VAPID subject, alerts only while open")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /Send push in 8 s/ })).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("Test without push support: the in-page notification, as before", async () => {
    wp.supported = false;
    const N = Object.assign(vi.fn(), { permission: "granted" });
    vi.stubGlobal("Notification", N);
    try {
      const user = await openSettings();
      await user.click(screen.getByRole("button", { name: "Test" }));
      expect(await screen.findByText("✓ Fired — check your OS tray.")).toBeInTheDocument();
      expect(N).toHaveBeenCalledWith("Inflowwww test", expect.objectContaining({ tag: "chatterly-test" }));
      expect(wp.subscribePush).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("the OS checkbox: off drops the relay's row; on subscribes from the tap", async () => {
    const user = await openSettings();
    const box = screen.getByRole("checkbox", { name: "OS notification when tab is unfocused" });
    expect(box).toBeChecked();
    await user.click(box);
    expect(wp.unsubscribePush).toHaveBeenCalledTimes(1);
    expect(wp.subscribePush).not.toHaveBeenCalled();
    await user.click(box);
    expect(wp.subscribePush).toHaveBeenCalledWith(expect.objectContaining({ osPing: true }));
  });

  it("permission denied: says alerts are blocked and where to allow them, not the generic failure", async () => {
    vi.stubGlobal("Notification", Object.assign(vi.fn(), { permission: "denied" }));
    wp.subscribePush.mockRejectedValueOnce(new DOMException("Registration failed - permission denied", "NotAllowedError"));
    try {
      const user = await openSettings();
      await user.click(screen.getByRole("button", { name: "Test" }));
      expect(await screen.findByText(DENIED_MSG)).toBeInTheDocument();
      expect(DENIED_MSG).toMatch(/site settings.*Settings > Notifications/);
      expect(Notification).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("an iPhone / iPad Safari tab (not installed): Add to Home Screen first, no subscribe", async () => {
    wp.ios = true;
    wp.supported = false;
    const user = await openSettings();
    await user.click(screen.getByRole("button", { name: "Test" }));
    expect(await screen.findByText(IOS_TAB_MSG)).toBeInTheDocument();
    expect(IOS_TAB_MSG).toMatch(/Add to Home Screen/);
    expect(wp.subscribePush).not.toHaveBeenCalled();
  });

  it("push wanted, never asked (permission default), not live: the panel says to tap Test", async () => {
    vi.stubGlobal("Notification", Object.assign(vi.fn(), { permission: "default" }));
    try {
      relayGet.mockResolvedValue({ list: [] });
      renderBell(<NotificationBell />);
      await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
      expect(await screen.findByRole("button", { name: "Tap Test to enable lock-screen alerts" })).toBeInTheDocument();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("granted, live: no hint", async () => {
    vi.stubGlobal("Notification", Object.assign(vi.fn(), { permission: "granted" }));
    wp.state.id = "sub-1";
    try {
      relayGet.mockResolvedValue({ list: [] });
      renderBell(<NotificationBell />);
      await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
      await screen.findByText("No notifications.");
      expect(screen.queryByRole("button", { name: "Tap Test to enable lock-screen alerts" })).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("a lazy subscribe that failed: the panel says to tap Test", async () => {
    wp.state.failed = "Registration failed - permission denied";
    relayGet.mockResolvedValue({ list: [] });
    renderBell(<NotificationBell />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await userEvent.click(await screen.findByRole("button", { name: "Tap Test to enable lock-screen alerts" }));
    expect(screen.getByRole("button", { name: "Test" })).toBeInTheDocument();
  });

  it("schedules an idle preload of the panel chunk on mount without fetching notifications", async () => {
    vi.useFakeTimers();
    idlePreloader.reset();
    const preloadSpy = vi.spyOn(bellPanelMod, "preload").mockResolvedValue({} as never);
    try {
      const { unmount } = renderBell(<NotificationBell />);
      expect(preloadSpy).not.toHaveBeenCalled();
      unmount();
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(preloadSpy).not.toHaveBeenCalled();

      renderBell(<NotificationBell />);
      await act(async () => { await vi.advanceTimersByTimeAsync(40 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS); });
      expect(preloadSpy).toHaveBeenCalledTimes(1);
      expect(relayGet).not.toHaveBeenCalled();
    } finally {
      preloadSpy.mockRestore();
      idlePreloader.reset();
      vi.useRealTimers();
    }
  });
});

describe("NotificationBell (each Creator's box is its own)", () => {
  const TWO: Acc[] = [{ id: "acc-1", nickname: "Creator One" }, { id: "acc-2", nickname: "Creator Two" }];
  const sale = (aid: string, id: string) => purchaseArrival(aid, { notif_id: id, fan_id: 42, amount_cents: 1000, name: "Fan X" }, "onlyfans");
  const ping = (aid: string, id: string) => {
    const a = sale(aid, id);
    act(() => { mirrorNotification(a); pingNotification(DEFAULT_NOTIF_SETTINGS, a); });
  };
  const notifReads = () => relayGet.mock.calls.filter(([p]) => String(p).startsWith("/api/of/v2/users/notifications"));

  beforeEach(() => {
    scope.accounts = TWO;
    relayGet.mockResolvedValue({ list: [] });
  });

  it.each(["topbar", "messages-pro"])("%s scoped to A: a sale on B neither counts nor lists; A's own sale does both", async (variant) => {
    const client = makeTestQueryClient();
    for (const aid of ["acc-1", "acc-2"]) client.setQueryData(["of-notif-count", aid], { all: 0, subscribed: 0 });
    renderBell(variant === "messages-pro"
      ? <NotificationBell variant="messages-pro" classNames={{ button: "", icon: "", badge: "", panel: "" }} />
      : <NotificationBell />, client);
    ping("acc-2", "p2");
    expect(screen.queryByTestId("bell-count")).toBeNull();
    ping("acc-1", "p1");
    if (variant === "topbar") expect(screen.getByTestId("bell-count")).toHaveTextContent("1");
    else expect(await screen.findByRole("button", { name: "Notifications 1" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /^Notifications/ }));
    if (variant === "messages-pro") {
      const pill = screen.getByRole("button", { name: /^Purchases/ });
      expect(pill).toHaveTextContent("Purchases1");
      await userEvent.click(pill);
    }
    expect(await screen.findAllByText(/Unlocked your PPV/)).toHaveLength(1);
    expect(screen.queryByText("Creator Two")).toBeNull();
    expect(notifReads().every(([, opts]) => (opts as { accountId: string }).accountId === "acc-1")).toBe(true);
  });

  it("All Creators scope: both Creators' sales count and list, each named", async () => {
    scope.accountId = null;
    renderBell(<NotificationBell />);
    ping("acc-1", "p1");
    ping("acc-2", "p2");
    expect(screen.getByTestId("bell-count")).toHaveTextContent("2");

    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findAllByText(/Unlocked your PPV/)).toHaveLength(2);
    expect(screen.getByText("Creator Two")).toBeInTheDocument();
  });
});

describe("NotificationBell (one tip, one row)", () => {
  const at = new Date().toISOString();
  const feedRow = { type: "tip", createdAt: at, text: "sent you a $10.00 tip", user: { id: 42, name: "Fan X" } };
  const openTips = async () => {
    writeNotifFilterId("tip", "topbar");
    const { queryClient } = renderBell(<NotificationBell />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    return queryClient;
  };

  it.each([["before the panel opens", 5700, 8700], ["while the panel is open", 5701, 8701]])(
    "a chat tip paired with OF's toast %s is not listed again beside OF's own row", async (when, mid, id) => {
    relayGet.mockResolvedValue({ list: [{ ...feedRow, id }] });
    const chat = dmArrival({ accountId: "acc-1", fanId: 42, fromId: 42, msg: { id: mid, isTip: true, tipAmount: 10, createdAt: at } }, "onlyfans");
    const toast = toastArrival("acc-1", {
      id, type: "tip", text: 'sent you a <a href="https://onlyfans.com/my/chats/chat/42/">$10.00 tip</a>', data: { relatedUser: { id: 42 } },
    })!;
    mirrorNotification(oneTip(chat, Date.now()));
    const pair = () => expect(oneTip(toast, Date.now()).id).toBe(`m${mid}`);
    if (when === "before the panel opens") pair();
    await openTips();
    if (when === "while the panel is open") {
      await screen.findByText(/sent you a/);
      expect(screen.getByText(/Tipped you/)).toBeInTheDocument();
      await act(async () => pair());
    }
    expect(await screen.findAllByText(/sent you a/)).toHaveLength(1);
    expect(screen.queryByText(/Tipped you/)).toBeNull();
  });

  it("a history row known by a list row's other id is not listed again", async () => {
    relayGet.mockResolvedValue({ list: [] });
    appendNotifHistory({ id: "9001", accountId: "acc-1", type: "tip", typeKey: "tip", user: {}, text: "Tipped you $10", createdAt: at });
    const client = await openTips();
    await screen.findByText(/Tipped you/);
    act(() => { client.setQueryData(["notif-list", "acc-1", "tip"], [{ ...feedRow, id: "m555", alsoIds: ["9001"] }]); });
    expect(await screen.findAllByText(/sent you a/)).toHaveLength(1);
    expect(screen.queryByText(/Tipped you/)).toBeNull();
  });
});

describe("NotificationBell split inbox tag", () => {
  it.each(["topbar", "messages-pro"] as const)("%s shows Inbox N for split Creators and hides it for unsplit", async (variant) => {
    scope.accounts = ONE;
    scope.accountId = "acc-1";
    let groupCount = 2;
    const at = new Date().toISOString();
    relayGet.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/split-inbox")) {
        return { account_id: "acc-1", config: { group_count: groupCount, assignments: groupCount > 1 ? { 7: 2 } : {} } };
      }
      if (String(path).includes("type=tip") || String(path).startsWith("/api/of/v2/users/notifications")) {
        return { list: [{ id: 1, type: "tip", createdAt: at, text: "sent you a tip", user: { id: 7, name: "Ann", username: "ann" } }] };
      }
      return { list: [] };
    });
    writeNotifFilterId("tip", variant === "messages-pro" ? "pro" : "topbar");
    const first = renderBell(variant === "messages-pro"
      ? <NotificationBell variant="messages-pro" classNames={{ button: "", icon: "", badge: "", panel: "" }} />
      : <NotificationBell />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("Inbox 2")).toHaveAttribute("data-inbox-group", "2");
    first.unmount();

    groupCount = 1;
    renderBell(variant === "messages-pro"
      ? <NotificationBell variant="messages-pro" classNames={{ button: "", icon: "", badge: "", panel: "" }} />
      : <NotificationBell />);
    await userEvent.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("Ann");
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => String(p).startsWith("/admin/split-inbox"))).toBe(true));
    expect(screen.queryByText(/^Inbox \d+$/)).toBeNull();
  });
});
