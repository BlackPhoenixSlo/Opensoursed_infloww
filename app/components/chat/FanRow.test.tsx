import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const relayGet = vi.hoisted(() => vi.fn(async (_path: string, _ctx?: unknown): Promise<unknown> => ({})));
vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: (path: string, ctx?: unknown) => relayGet(path, ctx) },
}));
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Profiler } from "react";

import { clearChatDrafts, writeChatDraft } from "@/lib/chatDrafts";
import { applyTypingEvent } from "@/lib/fanTyping";
import type { OFChatItem } from "@/lib/relay";
import type { QueryClient } from "@tanstack/react-query";
import { onlineSubscribersKey } from "@/hooks/useOnlineSubscribers";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { expectDomOrder } from "./composerTestHarness";
import { FanRow } from "./FanRow";
import { NOT_WIRED } from "./NotWired";

const ACCOUNT_ID = "100000001";
const FAN = { id: 200000001, name: "Fixture Fan One", username: "fixturefanone" };
const NOW = Date.parse("2026-10-13T12:00:00Z");

const CHAT = {
  withUser: { ...FAN, avatar: null },
  lastMessage: { id: 800000001, text: "Hello there", fromUser: FAN, createdAt: "2026-10-13T11:00:00Z" },
  hasUnread: false,
  unreadMessagesCount: 0,
  __accountId: ACCOUNT_ID,
} as OFChatItem;

function renderRow(props: Partial<Parameters<typeof FanRow>[0]> = {}, client?: QueryClient) {
  const callbacks = {
    onSelect: vi.fn(),
    schedulePrefetch: vi.fn(),
    cancelPrefetch: vi.fn(),
    prefetchNow: vi.fn(),
    selectedRowRef: vi.fn(),
  };
  renderWithProviders(
    <FanRow
      chat={CHAT}
      accountId={ACCOUNT_ID}
      profile={undefined}
      totalSpendCents={null}
      spendCurrency="USD"
      subscriptionStatus={null}
      expiredAt={null}
      lastPurchase={null}
      lastPpvPurchase={null}
      selected={false}
      oweDot={false}
      account={null}
      now={NOW}
      {...callbacks}
      {...props}
    />,
    client,
  );
  return callbacks;
}

const row = () => screen.getByRole("button", { name: /Fixture Fan One/ });

const HOUR = 3_600_000;
const before = (ms: number) => new Date(NOW - ms).toISOString();

function badgesShown() {
  const r = row();
  return {
    New: within(r).queryByText("New", { exact: true }) !== null,
    "🔥": within(r).queryByRole("img", { name: "Bought a PPV within 7 days" }) !== null,
    "❄️": within(r).queryByRole("img", { name: "No message for over 72 hours" }) !== null,
    Off: within(r).queryByText("Off", { exact: true }) !== null,
    "❌": within(r).queryByRole("img", { name: "Subscription expired" }) !== null,
  };
}
const NONE = { New: false, "🔥": false, "❄️": false, Off: false, "❌": false };
const chatAt = (createdAt: string) => ({ ...CHAT, lastMessage: { ...CHAT.lastMessage!, createdAt } });

afterEach(cleanup);

describe("FanRow", () => {
  it("reads today's time as Infloww's \"7:02 pm\": numeric hour, lower case (page-parity 07 FL14)", () => {
    const at = new Date(2026, 9, 13, 19, 2);
    renderRow({ chat: chatAt(at.toISOString()), now: new Date(2026, 9, 13, 20, 0).getTime() });
    expect(within(row()).getByText("7:02 pm")).toBeInTheDocument();
  });

  it("shows an unsent draft as \"[Draft] …\" in place of the preview, except on the open chat", () => {
    writeChatDraft(ACCOUNT_ID, FAN.id, "see you later");
    try {
      renderRow();
      expect(within(row()).getByText("[Draft] see you later")).toBeInTheDocument();
      expect(row()).not.toHaveTextContent("Hello there");

      cleanup();
      renderRow({ selected: true });
      expect(within(row()).queryByText(/\[Draft\]/)).not.toBeInTheDocument();
      expect(row()).toHaveTextContent("Hello there");
    } finally {
      clearChatDrafts();
    }
  });

  it("typing a draft for the selected row re-renders that row zero times", () => {
    let commits = 0;
    try {
      renderWithProviders(
        <Profiler id="row" onRender={() => { commits++; }}>
          <FanRow
            chat={CHAT} accountId={ACCOUNT_ID} profile={undefined} totalSpendCents={null} spendCurrency="USD"
            subscriptionStatus={null} expiredAt={null} lastPurchase={null} lastPpvPurchase={null}
            selected oweDot={false} account={null} now={NOW}
            onSelect={vi.fn()} schedulePrefetch={vi.fn()} cancelPrefetch={vi.fn()} prefetchNow={vi.fn()}
            selectedRowRef={vi.fn()}
          />
        </Profiler>,
      );
      commits = 0;
      for (const text of ["h", "he", "hel", "hell", "hello"]) act(() => writeChatDraft(ACCOUNT_ID, FAN.id, text));
      expect(commits).toBe(0);
    } finally {
      clearChatDrafts();
    }
  });

  it("shows \"is typing…\" in place of the preview while the Fan types", () => {
    renderRow();
    act(() => applyTypingEvent({ chat_typing: { fan_id: FAN.id }, __account_id: ACCOUNT_ID }, "chat_typing"));
    expect(row()).toHaveTextContent("is typing…");
    expect(row()).not.toHaveTextContent("Hello there");
    act(() => applyTypingEvent({ api2_chat_message: { fromUser: { id: FAN.id } }, __account_id: ACCOUNT_ID }, "api2_chat_message"));
    expect(row()).toHaveTextContent("Hello there");
  });

  it("no 🔒 on our free text that OF flags lockedText; hover shows the whole message, a PPV's 🔒 explained", () => {
    const me = { id: Number(ACCOUNT_ID), name: "Me" };
    renderRow({ chat: { ...CHAT, lastMessage: { ...CHAT.lastMessage, id: 9001, text: "hellooo", fromUser: me, isFree: true, lockedText: true } } });
    expect(within(row()).getByText("you: hellooo")).toHaveAttribute("title", "hellooo");

    cleanup();
    renderRow({ chat: { ...CHAT, lastMessage: { ...CHAT.lastMessage, id: 9002, text: "new set", fromUser: me, isFree: false, mediaCount: 3 } } });
    expect(within(row()).getByText("you: 🔒 new set")).toHaveAttribute("title", "🔒 paid message (PPV)\nnew set");
  });

  it("puts aria-current=\"true\" on the selected row", () => {
    renderRow({ selected: true });
    expect(row()).toHaveAttribute("aria-current", "true");
  });

  it("leaves aria-current off an unselected row", () => {
    renderRow({ selected: false });
    expect(row()).not.toHaveAttribute("aria-current");
  });

  it("warms the Fan up on hover, focus and press, cancels on leave and blur, and selects on click", async () => {
    const cb = renderRow();

    fireEvent.mouseEnter(row());
    expect(cb.schedulePrefetch).toHaveBeenCalledTimes(1);
    expect(cb.schedulePrefetch).toHaveBeenLastCalledWith(ACCOUNT_ID, FAN.id, "hover");

    fireEvent.focus(row());
    expect(cb.schedulePrefetch).toHaveBeenCalledTimes(2);
    expect(cb.schedulePrefetch).toHaveBeenLastCalledWith(ACCOUNT_ID, FAN.id, "focus");

    fireEvent.mouseLeave(row());
    expect(cb.cancelPrefetch).toHaveBeenCalledTimes(1);
    fireEvent.blur(row());
    expect(cb.cancelPrefetch).toHaveBeenCalledTimes(2);

    fireEvent.pointerDown(row());
    expect(cb.prefetchNow).toHaveBeenCalledTimes(1);
    expect(cb.prefetchNow).toHaveBeenCalledWith(ACCOUNT_ID, FAN.id);

    expect(cb.onSelect).not.toHaveBeenCalled();
    await userEvent.click(row());
    expect(cb.onSelect).toHaveBeenCalledTimes(1);
    expect(cb.onSelect).toHaveBeenCalledWith({ accountId: ACCOUNT_ID, fanId: FAN.id, chat: CHAT });
  });

  it("marks a restricted Fan and a Fan who needs a human with their icons, and lights Off from the chat's autoRenewOff", () => {
    renderRow();
    expect(within(row()).queryByRole("img", { name: "User is restricted" })).not.toBeInTheDocument();
    expect(within(row()).queryByRole("img", { name: "Needs human" })).not.toBeInTheDocument();
    expect(badgesShown()).toEqual(NONE);

    cleanup();
    renderRow({ chat: { ...CHAT, withUser: { ...CHAT.withUser, isRestricted: true, needsHuman: true, autoRenewOff: true } } });
    expect(within(row()).getByRole("img", { name: "User is restricted" })).toBeInTheDocument();
    expect(within(row()).getByRole("img", { name: "Needs human" })).toBeInTheDocument();
    expect(badgesShown()).toEqual({ ...NONE, Off: true });
  });

  it("in select mode a click toggles the pick and does not open the chat; aria-pressed follows the pick", async () => {
    const onTogglePick = vi.fn();
    const cb = renderRow({ onTogglePick, picked: false });
    expect(row()).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(row());
    expect(onTogglePick).toHaveBeenCalledTimes(1);
    expect(cb.onSelect).not.toHaveBeenCalled();

    cleanup();
    renderRow({ onTogglePick, picked: true });
    expect(row()).toHaveAttribute("aria-pressed", "true");

    cleanup();
    renderRow();
    expect(row()).not.toHaveAttribute("aria-pressed");
  });

  it("shows the owe dot only when the row is told to show it", () => {
    renderRow({ oweDot: false });
    expect(screen.queryByRole("img", { name: "Read · awaiting your reply" })).not.toBeInTheDocument();

    cleanup();
    renderRow({ oweDot: true });
    expect(screen.getByRole("img", { name: "Read · awaiting your reply" })).toBeInTheDocument();
  });

  it("always draws the avatar dot: green when the row, a cached OF online list or a last-seen under 5 minutes says online, grey otherwise", async () => {
    renderRow({ chat: { ...CHAT, isOnline: true } });
    expect(within(row()).getByRole("img", { name: "Online" })).toHaveClass("bg-[var(--inf-online,var(--color-ok))]");

    cleanup();
    renderRow({ chat: { ...CHAT, withUser: { ...CHAT.withUser, lastSeen: new Date(Date.now() - 4 * 60_000).toISOString() } } as OFChatItem });
    expect(within(row()).getByRole("img", { name: "Online" })).toBeInTheDocument();

    cleanup();
    renderRow({ profile: { id: FAN.id, lastSeen: new Date(Date.now() - 6 * 60_000).toISOString() } as never });
    const off = within(row()).getByRole("img", { name: "Offline" });
    expect(off).toHaveClass("bg-[var(--inf-offline,var(--color-fg-dim))]");
    expect(within(row()).queryByRole("img", { name: "Online" })).not.toBeInTheDocument();

    cleanup();
    const client = makeTestQueryClient();
    client.setQueryData(onlineSubscribersKey(ACCOUNT_ID), { ids: new Set([String(FAN.id)]), fans: [], hasMore: false, writtenAt: Date.now() });
    renderRow({}, client);
    expect(within(row()).getByRole("img", { name: "Online" })).toBeInTheDocument();
    expect(relayGet.mock.calls.filter(([p]) => p === "/api/of/v2/subscribers/online-ids")).toHaveLength(0);
  });

  it("rings the online dot in the row's background: the pane, the hover fill, the selected fill", () => {
    renderRow({ chat: { ...CHAT, isOnline: true } });
    let dot = within(row()).getByRole("img", { name: "Online" });
    expect(dot).toHaveClass("border-[var(--inf-pane,var(--color-panel))]");
    expect(row()).toHaveClass("group", "hover:bg-bg-elev-1");
    expect(dot).toHaveClass("group-hover:border-bg-elev-1");

    cleanup();
    renderRow({ selected: true, chat: { ...CHAT, isOnline: true } });
    dot = within(row()).getByRole("img", { name: "Online" });
    expect(row()).toHaveClass("bg-[var(--inf-row-selected,var(--color-bg-elev-1))]");
    expect(dot).toHaveClass("border-[var(--inf-row-selected,var(--color-bg-elev-1))]", "group-hover:border-bg-elev-1");
  });

  it("draws the avatar circle in its own grey, never the selected row's fill, with light initials", () => {
    renderRow({ selected: true });
    const circle = within(row()).getByText("FI").parentElement!;
    expect(circle).toHaveClass("bg-[var(--inf-list-avatar,var(--color-bg-elev-2))]");
    expect(circle.className).not.toMatch(/inf-row-selected/);
    expect(within(row()).getByText("FI")).toHaveClass("text-fg");
  });

  it("marks an unread row with the 9px unread dot and a bold preview, and a muted row with the mute icon and no dimming", () => {
    renderRow();
    expect(screen.getByText("Hello there")).not.toHaveClass("font-semibold");
    expect(screen.queryByRole("img", { name: /^Unread/ })).not.toBeInTheDocument();

    cleanup();
    renderRow({ chat: { ...CHAT, hasUnread: true, unreadMessagesCount: 3 } });
    const dot = within(row()).getByRole("img", { name: "Unread (3)" });
    expect(dot).toHaveAttribute("title", "Unread (3)");
    expect(within(row()).queryByText("3")).not.toBeInTheDocument();
    expect(screen.getByText("Hello there")).toHaveClass("font-semibold");

    cleanup();
    renderRow({ chat: { ...CHAT, isMutedNotifications: true } });
    expect(within(row()).getByRole("img", { name: "Muted notifications" })).toBeInTheDocument();
    expect(row().querySelector("[class*='opacity-']")).toBeNull();
    expect(row().className).not.toMatch(/opacity-/);
  });

  it("puts \"last buy …\" and \"renews/ends …\" in the row's tooltip and draws only two lines", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
    try {
      renderRow();
      expect(row()).not.toHaveAttribute("title");

      cleanup();
      renderRow({
        totalSpendCents: 4200,
        lastPurchase: "2026-10-13T09:00:00Z",
        subscriptionStatus: "active",
        expiredAt: "2026-10-18T12:00:00Z",
      });
      expect(row()).toHaveAttribute("title", "$42 · last buy 3h ago · renews in 5d");
      expect(within(row()).getByText("Fixture Fan One")).toBeInTheDocument();
      expect(within(row()).getByText("@fixturefanone")).toBeInTheDocument();
      expect(within(row()).getByText("Hello there")).toBeInTheDocument();
      expect(within(row()).getAllByText(/\$42/)).toEqual([within(row()).getByText("$42", { exact: true })]);
      expect(row()).not.toHaveTextContent("last buy");
      expect(row()).not.toHaveTextContent("renews");

      cleanup();
      renderRow({
        lastPurchase: null,
        subscriptionStatus: "set to expire",
        expiredAt: "2026-10-18T12:00:00Z",
      });
      expect(row()).toHaveAttribute("title", "ends in 5d");
      expect(row()).not.toHaveTextContent("ends in 5d");
    } finally {
      vi.useRealTimers();
    }
  });

  it("lights New, 🔥, ❄️ and Off each on its own, New and 🔥 through exactly 7×24h and ❄️ only past 72h, and a missing, unparseable or future time lights nothing", () => {
    renderRow();
    expect(badgesShown()).toEqual(NONE);

    const cases: Array<[string, Partial<Parameters<typeof FanRow>[0]>, typeof NONE]> = [
      ["subscribed exactly 7×24h ago", { subscribedAt: before(7 * 24 * HOUR) }, { ...NONE, New: true }],
      ["subscribed 1s past 7×24h", { subscribedAt: before(7 * 24 * HOUR + 1000) }, NONE],
      ["subscribed an hour from now", { subscribedAt: before(-HOUR) }, NONE],
      ["an unparseable subscribe time", { subscribedAt: "not a date" }, NONE],
      ["a PPV an hour ago", { lastPpvPurchase: before(HOUR) }, { ...NONE, "🔥": true }],
      ["a PPV exactly 7×24h ago", { lastPpvPurchase: before(7 * 24 * HOUR) }, { ...NONE, "🔥": true }],
      ["a PPV 1s past 7×24h", { lastPpvPurchase: before(7 * 24 * HOUR + 1000) }, NONE],
      ["a PPV an hour from now", { lastPpvPurchase: before(-HOUR) }, NONE],
      ["an unparseable PPV time", { lastPpvPurchase: "not a date" }, NONE],
      ["last message exactly 72h ago", { chat: chatAt(before(72 * HOUR)) }, NONE],
      ["last message 1s past 72h", { chat: chatAt(before(72 * HOUR + 1000)) }, { ...NONE, "❄️": true }],
      ["last message an hour from now", { chat: chatAt(before(-HOUR)) }, NONE],
      ["an unparseable last message time", { chat: chatAt("not a date") }, NONE],
      ["no message at all", { chat: { ...CHAT, lastMessage: undefined } }, NONE],
      ["renewal off, ending in 5 days", { subscriptionStatus: "Set to Expire", expiredAt: before(-5 * 24 * HOUR) },
        { ...NONE, Off: true }],
      ["renewing, in 5 days", { subscriptionStatus: "active", expiredAt: before(-5 * 24 * HOUR) }, NONE],
    ];
    for (const [label, props, shown] of cases) {
      cleanup();
      renderRow(props);
      expect({ label, ...badgesShown() }).toEqual({ label, ...shown });
    }

    cleanup();
    renderRow({
      subscribedAt: before(HOUR),
      lastPpvPurchase: before(HOUR),
      chat: chatAt(before(100 * HOUR)),
      subscriptionStatus: "Set to Expire",
      expiredAt: before(-5 * 24 * HOUR),
    });
    const order = [
      within(row()).getByText("Fixture Fan One"),
      within(row()).getByText("@fixturefanone"),
      within(row()).getByText("New", { exact: true }),
      within(row()).getByRole("img", { name: "Bought a PPV within 7 days" }),
      within(row()).getByRole("img", { name: "No message for over 72 hours" }),
      within(row()).getByText("Off", { exact: true }),
    ];
    for (let i = 1; i < order.length; i++) {
      expect(order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });

  it("turns an expired Fan's avatar into the red ✕, without \"Off\" even when renewal is off", () => {
    renderRow({ subscriptionStatus: "Set to Expire", expiredAt: before(24 * HOUR) });
    expect(badgesShown()).toEqual({ ...NONE, "❌": true });
    const mark = within(row()).getByRole("img", { name: "Subscription expired" });
    expect(mark).toHaveClass("bg-err");
    expect(within(row()).queryByText("FI")).not.toBeInTheDocument();

    cleanup();
    renderRow({ subscriptionStatus: "Set to Expire", expiredAt: before(-24 * HOUR) });
    expect(badgesShown()).toEqual({ ...NONE, Off: true });

    cleanup();
    renderRow({ subscriptionStatus: "active", expiredAt: before(1000) });
    expect(badgesShown()).toEqual({ ...NONE, "❌": true });
    cleanup();
    renderRow({ subscriptionStatus: "active", expiredAt: "not a date" });
    expect(badgesShown()).toEqual(NONE);

    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW + 30 * 24 * HOUR);
    try {
      cleanup();
      renderRow({ subscriptionStatus: "Set to Expire", expiredAt: before(-24 * HOUR) });
      expect(badgesShown()).toEqual({ ...NONE, Off: true });
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps a spender's avatar with the Total spend in a pill under it, \"$0\" for a known zero, an expired spender's \"$N\" under the ✕, and no pill while spend is unknown", () => {
    const withPhoto = { ...CHAT, withUser: { ...CHAT.withUser, avatar: "https://cdn.example.invalid/fan.jpg" } };
    const photo = () => within(row()).queryByRole("presentation");

    renderRow({ chat: withPhoto, totalSpendCents: 4_500 });
    expect(photo()).toBeInTheDocument();
    expect(within(row()).getByText("$45", { exact: true })).toHaveClass("text-warn");
    expect(within(row()).getAllByText(/^\$/)).toHaveLength(1);

    cleanup();
    renderRow({ chat: withPhoto, totalSpendCents: 0 });
    expect(photo()).toBeInTheDocument();
    expect(within(row()).getByText("$0", { exact: true })).toHaveClass("text-warn");

    cleanup();
    renderRow({ chat: withPhoto, totalSpendCents: 23_000, subscriptionStatus: "Set to Expire", expiredAt: before(24 * HOUR) });
    expect(within(row()).getByRole("img", { name: "Subscription expired" })).toBeInTheDocument();
    expect(within(row()).getByText("$230", { exact: true })).toHaveClass("text-warn");
    expect(photo()).not.toBeInTheDocument();

    cleanup();
    renderRow({ chat: withPhoto, totalSpendCents: 0, subscriptionStatus: "Set to Expire", expiredAt: before(24 * HOUR) });
    expect(within(row()).getByRole("img", { name: "Subscription expired" })).toBeInTheDocument();
    expect(within(row()).getByText("$0", { exact: true })).toHaveClass("text-warn");

    cleanup();
    renderRow({ chat: withPhoto, totalSpendCents: null });
    expect(photo()).toBeInTheDocument();
    expect(within(row()).queryByText(/^\$/)).not.toBeInTheDocument();

    cleanup();
    renderRow({ totalSpendCents: 4_500 });
    expect(within(row()).getByText("FI")).toBeInTheDocument();
    expect(within(row()).getByText("$45", { exact: true })).toBeInTheDocument();
  });

  it("shows the manual-PPV \"0/82\" chip, coloured by level, after the preview with %, highest and lowest on hover, and none under 5 sent", () => {
    const chip = () => within(row()).queryByText(/^\d+\/\d+$/);

    renderRow({ ppvSent: 82, ppvBought: 0, ppvHighestCents: 2500, ppvLowestCents: 999 });
    const tip = "Never buys: bought 0 of 82 manual PPVs (0%) · highest $25 · lowest $9.99";
    expect(chip()).toHaveTextContent("0/82");
    expect(chip()).toHaveAttribute("title", tip);
    expect(chip()).toHaveClass("text-err", "shrink-0");
    expect(within(row()).getByRole("img", { name: tip })).toBe(chip());
    expectDomOrder([within(row()).getByText("Hello there"), chip()!]);

    cleanup();
    renderRow({ ppvSent: 10, ppvBought: 3, ppvHighestCents: 1500, ppvLowestCents: 700 });
    expect(chip()).toHaveTextContent("3/10");
    expect(chip()).toHaveClass("text-ok");

    cleanup();
    renderRow({ ppvSent: 4, ppvBought: 0, ppvHighestCents: 1000, ppvLowestCents: 1000 });
    expect(chip()).not.toBeInTheDocument();

    cleanup();
    renderRow({});
    expect(chip()).not.toBeInTheDocument();
  });

  it("shows the verified badge between the name and the @handle when the chat's user or the cached profile says verified, and none otherwise", () => {
    const verified = () => within(row()).queryByRole("img", { name: "Verified" });

    renderRow({ chat: { ...CHAT, withUser: { ...CHAT.withUser, isVerified: true } } });
    expect(verified()).toBeInTheDocument();
    expectDomOrder([within(row()).getByText("Fixture Fan One"), verified()!, within(row()).getByText("@fixturefanone")]);

    cleanup();
    renderRow({ profile: { ...FAN, isVerified: true } });
    expect(verified()).toBeInTheDocument();

    cleanup();
    renderRow({ profile: { ...FAN } });
    expect(verified()).not.toBeInTheDocument();

    cleanup();
    renderRow({ chat: { ...CHAT, withUser: { ...CHAT.withUser, isVerified: false } }, profile: { ...FAN, isVerified: false } });
    expect(verified()).not.toBeInTheDocument();
  });

  it("ends line one in a muted ✕ named \"Not wired\" whose click shows its excuse and neither selects the row nor warms the Fan", async () => {
    const cb = renderRow({ subscriptionStatus: "Set to Expire", expiredAt: before(-5 * 24 * HOUR) });
    const x = within(row()).getByRole("img", { name: "Not wired" });
    expect(x).toHaveAttribute("title", `not wired: ${NOT_WIRED.rowClose}`);
    expect(x).toHaveClass("text-fg-dim");
    expectDomOrder([within(row()).getByText("@fixturefanone"), within(row()).getByText("Off", { exact: true }), x]);

    fireEvent.pointerDown(x);
    await userEvent.click(x);
    expect(within(row()).getByRole("status")).toHaveTextContent(NOT_WIRED.rowClose);
    expect(cb.onSelect).not.toHaveBeenCalled();
    expect(cb.prefetchNow).not.toHaveBeenCalled();
  });

  it("shows the muted bell after the time on a muted row, unread or not", () => {
    renderRow({ chat: { ...CHAT, hasUnread: true, unreadMessagesCount: 2, isMutedNotifications: true } });
    const bell = within(row()).getByRole("img", { name: "Muted notifications" });
    expectDomOrder([within(row()).getByText("Hello there"), bell]);

    cleanup();
    renderRow({ chat: { ...CHAT, isMutedNotifications: true }, oweDot: true });
    expect(within(row()).getByRole("img", { name: "Muted notifications" })).toBeInTheDocument();
  });

  it("draws no Edge marker on a muted unread row; a muted read owed row keeps the owe dot", () => {
    const marker = () => within(row()).queryByRole("img", { name: /^Unread|^Read · awaiting/ });

    renderRow({ chat: { ...CHAT, hasUnread: true, unreadMessagesCount: 2, isMutedNotifications: true }, oweDot: true });
    expect(marker()).toBeNull();

    cleanup();
    renderRow({ chat: { ...CHAT, isMutedNotifications: true }, oweDot: true });
    expect(marker()).toHaveAccessibleName("Read · awaiting your reply");

    cleanup();
    renderRow({ chat: { ...CHAT, hasUnread: true, unreadMessagesCount: 2, isMutedNotifications: false } });
    expect(marker()).toHaveAccessibleName("Unread (2)");
  });

  it("draws the unread and owe dots as Edge markers off the preview line, and unread wins over owe", () => {
    const previewLine = () => within(row()).getByText("Hello there").parentElement!;

    renderRow({ chat: { ...CHAT, hasUnread: true, unreadMessagesCount: 1 } });
    const unread = within(row()).getByRole("img", { name: "Unread (1)" });
    expect(previewLine()).not.toContainElement(unread);

    cleanup();
    renderRow({ oweDot: true });
    const owe = within(row()).getByRole("img", { name: "Read · awaiting your reply" });
    expect(previewLine()).not.toContainElement(owe);

    cleanup();
    renderRow({ chat: { ...CHAT, hasUnread: true, unreadMessagesCount: 1 }, oweDot: true });
    expect(within(row()).getByRole("img", { name: "Unread (1)" })).toBeInTheDocument();
    expect(within(row()).queryByRole("img", { name: "Read · awaiting your reply" })).not.toBeInTheDocument();
  });

  it("reads a Total spend above $9,999 in \"k\" and a smaller one in whole dollars", () => {
    const cases: Array<[number, string]> = [
      [999_900, "$9,999"],
      [999_949, "$9,999"],
      [999_950, "$10k"],
      [1_000_000, "$10k"],
      [1_248_000, "$12.5k"],
      [4_250, "$43"],
      [100, "$1"],
    ];
    for (const [cents, shown] of cases) {
      cleanup();
      renderRow({ totalSpendCents: cents });
      expect({ cents, shown: within(row()).getByText(/^\$/).textContent }).toEqual({ cents, shown });
    }
  });

  describe("right-click menu", () => {
    const POPOUT_HREF = "/messages-pro/100000001/200000001";
    const openItem = () => screen.queryByRole("button", { name: "Open in a new window" });
    let windowOpen: ReturnType<typeof vi.spyOn>;
    beforeEach(() => {
      windowOpen = vi.spyOn(window, "open").mockImplementation(() => null);
    });
    afterEach(() => windowOpen.mockRestore());

    it("offers \"Open in a new window\" on right-click, which opens the Fan's Deep link as a Pop-out window and closes", async () => {
      const cb = renderRow();
      expect(openItem()).toBeNull();

      expect(fireEvent.contextMenu(row())).toBe(false);
      await userEvent.click(openItem()!);

      expect(windowOpen).toHaveBeenCalledTimes(1);
      expect(windowOpen).toHaveBeenCalledWith(POPOUT_HREF, "_blank", "popup");
      expect(openItem()).toBeNull();
      expect(cb.onSelect).not.toHaveBeenCalled();
    });

    it("closes on Escape and on a press outside without opening anything", async () => {
      renderRow();
      fireEvent.contextMenu(row());
      expect(openItem()).toBeInTheDocument();
      await userEvent.keyboard("{Escape}");
      expect(openItem()).toBeNull();

      fireEvent.contextMenu(row());
      expect(openItem()).toBeInTheDocument();
      fireEvent.pointerDown(document.body);
      expect(openItem()).toBeNull();

      expect(windowOpen).not.toHaveBeenCalled();
    });

    it("leaves a left click selecting the row, with no menu", async () => {
      const cb = renderRow();
      await userEvent.click(row());
      expect(cb.onSelect).toHaveBeenCalledTimes(1);
      expect(cb.onSelect).toHaveBeenCalledWith({ accountId: ACCOUNT_ID, fanId: FAN.id, chat: CHAT });
      expect(openItem()).toBeNull();
      expect(windowOpen).not.toHaveBeenCalled();
    });
  });

  it("shows Inbox N badge only when inboxGroup is set", () => {
    renderRow({ inboxGroup: 2 });
    expect(within(row()).getByText("Inbox 2")).toHaveAttribute("data-inbox-group", "2");

    cleanup();
    renderRow({ inboxGroup: null });
    expect(within(row()).queryByText(/^Inbox \d+$/)).toBeNull();
  });
});
