import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

const { relayGet, relayPost, relayDelete, relayPatch } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  relayPost: vi.fn(),
  relayDelete: vi.fn(),
  relayPatch: vi.fn(),
}));

vi.mock("@/lib/relay", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...actual,
    relay: {
      get: (...args: unknown[]) => relayGet(...args),
      post: (...args: unknown[]) => relayPost(...args),
      delete: (...args: unknown[]) => relayDelete(...args),
      patch: (...args: unknown[]) => relayPatch(...args),
    },
    gifSearch: vi.fn().mockResolvedValue({ data: [], pagination: { total_count: 0, count: 0, offset: 0 } }),
    gifTrending: vi.fn().mockResolvedValue({ data: [], pagination: { total_count: 0, count: 0, offset: 0 } }),
    proxyImage: () => "",
  };
});

vi.mock("@/hooks/useCan", () => ({
  useCan: () => true,
  useCanOrFallback: () => true,
  useCapability: () => ({ mode: "show" }),
  useAccountPlatform: () => "onlyfans",
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
vi.mock("@/contexts/UserContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/UserContext")>();
  const value = { user: { user_id: "u1", username: "owner" }, loading: false, logout: vi.fn() };
  return { ...actual, useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/ChatterContext")>();
  const value = { chatter: null, loading: false, logout: vi.fn() };
  return { ...actual, useChatter: () => value, useOptionalChatter: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/EmployeeContext")>();
  const value = { current: null, hydrated: true, pickedId: null, clear: vi.fn() };
  return { ...actual, useEmployee: () => value };
});
vi.mock("@/hooks/useAccounts", () => ({
  useAccountLabel: () => "Creator",
  useAccounts: () => ({ data: { accounts: [{ id: "a1", nickname: "Alpha", has_session: true, is_active: true }] }, isSuccess: true }),
  useActiveAccounts: () => [{ id: "a1", nickname: "Alpha", has_session: true, is_active: true, platform: "onlyfans" }],
  usePlatformAccounts: () => [{ id: "a1", nickname: "Alpha", has_session: true, is_active: true, platform: "onlyfans" }],
}));
vi.mock("@/contexts/ModelGroupContext", () => ({
  useModelGroups: () => ({
    ready: true,
    groups: [],
    active: null,
    roster: [{ id: "a1", nickname: "Alpha", has_session: true, is_active: true }],
    pick: vi.fn(),
    save: vi.fn(),
    remove: vi.fn(),
  }),
}));

import { renderWithProviders } from "@/test-utils";
import type { AccountMeta, OFChatItem, OFMessage } from "@/lib/relay";
import { POPUP_Z } from "@/hooks/usePopupDismiss";
import { CopilotPicker } from "./CopilotPicker";
import { BubbleActions } from "./BubbleActions";
import { EmojiFavouritesButton } from "./EmojiFavourites";
import { TimedMessagePopover } from "./TimedMessagePopover";
import { HeaderTranslate } from "./HeaderTranslate";
import { ChatHeader } from "./ChatHeader";
import { EmojiPickerButton } from "./EmojiPickerButton";
import { TemplatePicker } from "./TemplatePicker";
import { GifPickerButton, GifPickerStrip } from "./GifPicker";
import { TagCreatorsPicker } from "./TagCreatorsPicker";
import { PinnedBar } from "./PinnedPanel";
import { PinnedPopoverBody } from "./PinnedPopover";
import { ModelGroupSelect } from "./ModelGroupSelect";
import { InsightsHead } from "./FanDrawerParts";
import { useOutsideClose } from "@/components/ui/Menu";
import { OpenInNewWindowMenu } from "./OpenInNewWindowMenu";
import { PpvTimelineChart } from "./PpvTimelineChart";
import type { PpvPoint } from "./fanDrawerSales";
import { FanListFilters } from "./FanListFilters";
import { FanListBulkBar } from "./FanListBulkBar";
import { FocusLine } from "@/components/assistant/FocusLine";
import { CreatorColumn } from "@/components/of-manager/CreatorColumn";
import { MP } from "@/lib/messagesPro";

const CHAT = {
  withUser: { id: 201, name: "Fan One", username: "fanone" },
  hasUnread: false,
  unreadMessagesCount: 0,
  isOnline: false,
  canSendMessage: true,
  isMutedNotifications: false,
} as unknown as OFChatItem;

const MSG = {
  id: 99,
  text: "Hello",
  createdAt: "2026-12-01T12:00:00Z",
  fromUser: { id: 100, name: "You" },
} as unknown as OFMessage;

beforeEach(() => {
  relayGet.mockReset().mockImplementation(async (path: string) => {
    if (path.includes("/templates")) return [];
    if (path.includes("/saved-replies")) return { replies: [] };
    return { items: [], list: [], hasMore: false };
  });
  relayPost.mockReset().mockResolvedValue({});
  relayDelete.mockReset().mockResolvedValue({});
  relayPatch.mockReset().mockResolvedValue({});
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("chat popups: placement, Escape, mutual exclusion, disabled close", () => {
  it("1. CopilotPicker portals clamped to 390px phone viewport and closes on Escape", async () => {
    const prevW = window.innerWidth;
    const prevH = window.innerHeight;
    Object.defineProperty(window, "innerWidth", { value: 390, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 844, configurable: true });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.getAttribute("title") === "AI Copilot") {
        return { top: 740, bottom: 772, left: 220, right: 260, width: 40, height: 32, x: 220, y: 740, toJSON: () => ({}) } as DOMRect;
      }
      return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });
    try {
      renderWithProviders(<CopilotPicker accountId="a1" fanId={201} onPick={vi.fn()} />);
      fireEvent.click(screen.getByRole("button", { name: "AI" }));
      const panel = await screen.findByRole("region", { name: "AI Copilot" });
      expect(panel.parentElement).toBe(document.body);
      expect(panel).toHaveClass("fixed", POPUP_Z);
      const right = parseFloat(panel.style.right);
      expect(390 - right - 320).toBeGreaterThanOrEqual(8);
      expect(right).toBeGreaterThanOrEqual(8);
      expect(parseFloat(panel.style.bottom)).toBeGreaterThan(0);

      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("region", { name: "AI Copilot" })).toBeNull();
    } finally {
      Object.defineProperty(window, "innerWidth", { value: prevW, configurable: true });
      Object.defineProperty(window, "innerHeight", { value: prevH, configurable: true });
    }
  });

  it("2. BubbleActions portals and flips up above composer on phone", () => {
    const prevW = window.innerWidth;
    const prevH = window.innerHeight;
    const prevMM = window.matchMedia;
    Object.defineProperty(window, "innerWidth", { value: 390, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 844, configurable: true });
    Object.defineProperty(window, "matchMedia", {
      value: (query: string) => ({
        matches: query.includes("767.98"),
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      }),
      configurable: true,
    });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.getAttribute("aria-label") === "More message actions") {
        return { top: 680, bottom: 712, left: 320, right: 356, width: 36, height: 32, x: 320, y: 680, toJSON: () => ({}) } as DOMRect;
      }
      if (this.hasAttribute("data-composer-area")) {
        return { top: 720, bottom: 844, left: 0, right: 390, width: 390, height: 124, x: 0, y: 720, toJSON: () => ({}) } as DOMRect;
      }
      return { top: 0, bottom: 200, left: 0, right: 240, width: 240, height: 200, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });
    try {
      renderWithProviders(
        <div className="h-chat">
          <BubbleActions
            platform="onlyfans"
            msg={MSG}
            side="right"
            canPin
            canReply
            canLike={false}
            canUnsend
            onTogglePin={vi.fn()}
            onQuoteReply={vi.fn()}
            onUnsend={vi.fn()}
            translation={{ kind: "off" }}
            translateTo="en"
          />
          <div data-composer-area />
        </div>,
      );
      fireEvent.click(screen.getByRole("button", { name: "More message actions" }));
      const menu = screen.getByRole("menu");
      expect(menu.parentElement).toBe(document.body);
      expect(menu).toHaveClass("fixed", POPUP_Z);
      expect(menu.style.top).toBe("auto");
      const menuBottomEdge = 844 - parseFloat(menu.style.bottom);
      expect(menuBottomEdge).toBeLessThan(680);
      expect(menuBottomEdge - parseFloat(menu.style.maxHeight)).toBeGreaterThanOrEqual(0);

      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("menu")).toBeNull();
    } finally {
      Object.defineProperty(window, "innerWidth", { value: prevW, configurable: true });
      Object.defineProperty(window, "innerHeight", { value: prevH, configurable: true });
      Object.defineProperty(window, "matchMedia", { value: prevMM, configurable: true });
    }
  });

  it("2b. BubbleActions Details portals and flips up above composer on desktop", () => {
    const prevW = window.innerWidth;
    const prevH = window.innerHeight;
    Object.defineProperty(window, "innerWidth", { value: 1440, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 900, configurable: true });
    let chatTop = 0;
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.getAttribute("aria-label") === "More message actions") {
        return { top: 620, bottom: 652, left: 1160, right: 1190, width: 30, height: 32, x: 1160, y: 620, toJSON: () => ({}) } as DOMRect;
      }
      if (this.hasAttribute("data-composer-area")) {
        return { top: 690, bottom: 900, left: 400, right: 1440, width: 1040, height: 210, x: 400, y: 690, toJSON: () => ({}) } as DOMRect;
      }
      if (this.classList.contains("h-chat")) {
        return { top: chatTop, bottom: 900, left: 400, right: 1440, width: 1040, height: 900 - chatTop, x: 400, y: chatTop, toJSON: () => ({}) } as DOMRect;
      }
      return { top: 0, bottom: 119, left: 0, right: 240, width: 240, height: 119, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });
    try {
      renderWithProviders(
        <div className="h-chat">
          <BubbleActions
            platform="onlyfans"
            msg={MSG}
            side="right"
            canPin={false}
            canReply
            canLike={false}
            canUnsend={false}
            onQuoteReply={vi.fn()}
            details={{ sentBy: "Nova", receipt: "seen", unlocked: false }}
            translation={{ kind: "off" }}
            translateTo="en"
          />
          <div data-composer-area />
        </div>,
      );
      fireEvent.click(screen.getByRole("button", { name: "More message actions" }));
      fireEvent.click(screen.getByRole("menuitem", { name: "Details" }));
      const panel = screen.getByRole("dialog", { name: "Message details" });
      expect(panel.parentElement).toBe(document.body);
      expect(panel).toHaveClass("fixed", POPUP_Z);
      expect(parseFloat(panel.style.bottom)).toBe(900 - 620 + 8);
      expect(panel.style.top).toBe("auto");

      fireEvent.scroll(document.querySelector(".h-chat")!);
      expect(screen.getByRole("dialog", { name: "Message details" })).toBe(panel);

      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("dialog", { name: "Message details" })).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "More message actions" }));
      fireEvent.click(screen.getByRole("menuitem", { name: "Details" }));
      expect(screen.getByRole("dialog", { name: "Message details" })).toBeInTheDocument();
      chatTop = 660;
      fireEvent.scroll(document.querySelector(".h-chat")!);
      expect(screen.queryByRole("dialog", { name: "Message details" })).toBeNull();
    } finally {
      Object.defineProperty(window, "innerWidth", { value: prevW, configurable: true });
      Object.defineProperty(window, "innerHeight", { value: prevH, configurable: true });
    }
  });

  it("3. Escape closes Emoji favourites, Timed message popover, and HeaderTranslate", async () => {
    renderWithProviders(
      <>
        <EmojiFavouritesButton />
        <TimedMessagePopover
          accountId="a1"
          fanId={201}
          canSend
          blocked={false}
          gifCount={0}
          onStart={vi.fn()}
          onPreset={vi.fn()}
        />
        <HeaderTranslate accountId="a1" />
      </>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Emoji favourites" }));
    expect(await screen.findByRole("region", { name: "Emoji favourites" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("region", { name: "Emoji favourites" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Timed message" }));
    expect(await screen.findByRole("region", { name: "Timed message" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("region", { name: "Timed message" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Translation settings" }));
    expect(screen.getByRole("region", { name: "Translation settings" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("region", { name: "Translation settings" })).toBeNull();
  });

  it("4. ChatHeader kebab closes on second click without reopening", async () => {
    renderWithProviders(
      <ChatHeader
        accountId="a1"
        fanId={201}
        chat={CHAT}
        name="Fan One"
        findOpen={false}
        onToggleFind={vi.fn()}
        refreshing={false}
        onRefresh={vi.fn()}
        onOpenNotes={vi.fn()}
        onEditName={vi.fn()}
        insightsOpen={false}
        onToggleInsights={vi.fn()}
      />,
    );
    const kebab = screen.getByRole("button", { name: "More actions" });
    fireEvent.pointerDown(kebab);
    fireEvent.click(kebab);
    expect(await screen.findByRole("menu", { name: "More actions" })).toBeInTheDocument();

    fireEvent.pointerDown(kebab);
    fireEvent.click(kebab);
    expect(screen.queryByRole("menu", { name: "More actions" })).toBeNull();
  });

  it("5a. Escape from the emoji search or the Scripts search puts focus back on its button, not <body>", async () => {
    renderWithProviders(<><EmojiPickerButton onInsert={vi.fn()} /><TemplatePicker accountId="a1" onPick={vi.fn()} /></>);
    const emoji = screen.getByRole("button", { name: "Emoji picker" });
    fireEvent.click(emoji);
    const search = await screen.findByPlaceholderText("Search emoji…");
    search.focus();
    fireEvent.keyDown(search, { key: "Escape" });
    expect(document.querySelector("[data-emoji-popover]")).toBeNull();
    await waitFor(() => expect(emoji).toHaveFocus());

    const scripts = screen.getByTitle("Insert saved template");
    fireEvent.click(scripts);
    const find = await screen.findByPlaceholderText(/Search/i);
    find.focus();
    fireEvent.keyDown(find, { key: "Escape" });
    await waitFor(() => expect(scripts).toHaveFocus());
  });

  it("5. EmojiPickerButton, non-wide TemplatePicker, GifPickerStrip, and TagCreatorsPopover close on Escape and mutually exclude", async () => {
    function Harness() {
      const [gifOpen, setGifOpen] = useState(false);
      return (
        <>
          <EmojiPickerButton onInsert={vi.fn()} />
          <TemplatePicker accountId="a1" onPick={vi.fn()} />
          <GifPickerButton open={gifOpen} onToggle={() => setGifOpen((v) => !v)} />
          {gifOpen && <GifPickerStrip accountId="a1" onPick={vi.fn()} onClose={() => setGifOpen(false)} />}
          <TagCreatorsPicker accountId="a1" selected={[]} onChange={vi.fn()} messagesPro />
        </>
      );
    }
    renderWithProviders(<Harness />);

    fireEvent.click(screen.getByRole("button", { name: "Emoji picker" }));
    await waitFor(() => expect(document.querySelector("[data-emoji-popover]")).toBeTruthy());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.querySelector("[data-emoji-popover]")).toBeNull();

    fireEvent.click(screen.getByTitle("Insert saved template"));
    expect(await screen.findByPlaceholderText(/Search/i)).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByPlaceholderText(/Search/i)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Emoji picker" }));
    await waitFor(() => expect(document.querySelector("[data-emoji-popover]")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "GIF picker" }));
    expect(screen.getByPlaceholderText("Search GIFs…")).toBeInTheDocument();
    expect(document.querySelector("[data-emoji-popover]")).toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByPlaceholderText("Search GIFs…")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Tag other Creators" }));
    expect(await screen.findByRole("region", { name: "Tag other Creators" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("region", { name: "Tag other Creators" })).toBeNull();
  });

  it("6. PinnedPopover closes on trigger click without reopening, closes on Escape, and clamps top", () => {
    const prevH = window.innerHeight;
    Object.defineProperty(window, "innerHeight", { value: 500, configurable: true });
    function Harness() {
      const [open, setOpen] = useState(true);
      return (
        <>
          <div data-chat-row />
          <PinnedBar pinned={[MSG]} open={open} onToggle={() => setOpen((v) => !v)} />
          {open && (
            <PinnedPopoverBody
              pinned={[MSG]}
              ownerUserId={100}
              onClose={() => setOpen(false)}
              onJumpTo={vi.fn()}
              paneClass={MP.panes.pinnedOverlay}
              ours={MP.ours.PinnedPanel}
            />
          )}
        </>
      );
    }
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.hasAttribute("data-chat-row")) {
        return { top: -50, bottom: -10, left: 0, right: 300, width: 300, height: 40, x: 0, y: -50, toJSON: () => ({}) } as DOMRect;
      }
      return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });
    try {
      renderWithProviders(<Harness />);
      const dialog = screen.getByRole("dialog", { name: "Pinned messages" });
      expect(parseFloat(dialog.style.top)).toBeGreaterThanOrEqual(8);

      const trigger = screen.getByRole("button", { name: /1 pinned message/i });
      fireEvent.pointerDown(trigger);
      fireEvent.click(trigger);
      expect(screen.queryByRole("dialog", { name: "Pinned messages" })).toBeNull();

      fireEvent.click(trigger);
      expect(screen.getByRole("dialog", { name: "Pinned messages" })).toBeInTheDocument();
      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("dialog", { name: "Pinned messages" })).toBeNull();
    } finally {
      Object.defineProperty(window, "innerHeight", { value: prevH, configurable: true });
    }
  });

  it("7. FanAvatarMenu submenu and ModelGroupSelect GroupForm close only the inner layer on Escape", async () => {
    renderWithProviders(
      <>
        <ChatHeader
          accountId="a1"
          fanId={201}
          chat={CHAT}
          name="Fan One"
          findOpen={false}
          onToggleFind={vi.fn()}
          refreshing={false}
          onRefresh={vi.fn()}
          onOpenNotes={vi.fn()}
          onEditName={vi.fn()}
          insightsOpen={false}
          onToggleInsights={vi.fn()}
        />
        <ModelGroupSelect className="" />
      </>,
    );

    fireEvent.click(screen.getByTitle("Avatar menu"));
    const listsBtn = await screen.findByRole("button", { name: /Add to lists/ });
    fireEvent.click(listsBtn);
    expect(screen.getByRole("button", { name: /← Back/ })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("button", { name: /← Back/ })).toBeNull();
    expect(screen.getByRole("menu", { name: "Avatar menu" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu", { name: "Avatar menu" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Model groups" }));
    fireEvent.click(screen.getByRole("button", { name: "New group…" }));
    expect(screen.getByLabelText("Group name")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByLabelText("Group name")).toBeNull();
    expect(screen.queryByRole("region", { name: "Model groups" })).toBeNull();
  });

  it("8. FocusLine and FanDrawerParts InsightsHead support ArrowDown/ArrowUp and Escape", () => {
    function DrawerHeadHarness() {
      const { open: addOpen, setOpen: setAddOpen, ref: addRef } = useOutsideClose();
      return (
        <InsightsHead
          uid="t"
          tab="insights"
          setTab={vi.fn()}
          blocks={{
            menu: [
              { id: "spending", on: true },
              { id: "notes", on: false },
            ],
            toggle: vi.fn(),
          }}
          onClose={vi.fn()}
          addOpen={addOpen}
          setAddOpen={setAddOpen}
          addRef={addRef}
        />
      );
    }
    const accounts: AccountMeta[] = [
      { id: "a1", nickname: "Alpha", has_session: true, is_active: true } as AccountMeta,
      { id: "a2", nickname: "Beta", has_session: true, is_active: true } as AccountMeta,
    ];
    renderWithProviders(
      <>
        <FocusLine
          focus={null}
          accounts={accounts}
          canGeneral
          started={false}
          held={false}
          appFocus={null}
          onPick={vi.fn()}
          onNewChat={vi.fn()}
        />
        <DrawerHeadHarness />
      </>,
    );

    const focusBtn = screen.getByRole("button", { name: /Help bot focus/ });
    fireEvent.click(focusBtn);
    fireEvent.keyDown(focusBtn, { key: "ArrowDown" });
    expect(screen.getByRole("menuitemradio", { name: /General/ })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(screen.getByRole("menuitemradio", { name: /Alpha/ })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("menu", { name: "Focus the help bot on" })).toBeNull();
    expect(focusBtn).toHaveFocus();

    const addBtn = screen.getByRole("button", { name: "Add block" });
    fireEvent.click(addBtn);
    fireEvent.keyDown(addBtn, { key: "ArrowDown" });
    expect(screen.getByRole("menuitemcheckbox", { name: "Spending behavior" })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("menu", { name: "Add block" })).toBeNull();
    expect(addBtn).toHaveFocus();
  });

  it("9. InboxSelector, AddToLists, TagCreatorsPicker, TimedMessagePopover close when disabled", async () => {
    const filterProps = {
      active: { kind: "builtin" as const, key: "all" as const },
      unreadCount: 0,
      activeCount: 0,
      oweReplyCount: 0,
      pinnedFolders: [],
      hasLists: false,
      showInboxSelector: true,
      groupCount: 2,
      group: null,
      inboxModels: null,
      fetching: false,
      markingAll: false,
      hasUnread: false,
      keepDrawerOpen: false,
      blurMode: "off" as const,
      compactMedia: false,
      sortMode: "recent" as const,
      chips: { priority: false, pinned: false, who_tipped: false, unread_tips: false },
      onActiveChange: vi.fn(),
      onOpenFolderPicker: vi.fn(),
      onRefresh: vi.fn(),
      onMarkAllRead: vi.fn(),
      onKeepDrawerOpenChange: vi.fn(),
      onBlurModeChange: vi.fn(),
      onCompactMediaChange: vi.fn(),
      onSortModeChange: vi.fn(),
      onOpenSplitInbox: vi.fn(),
      onGroupChange: vi.fn(),
      onModelGroupChange: vi.fn(),
      onSelectChats: vi.fn(),
    };
    const { rerender } = renderWithProviders(
      <FanListFilters {...filterProps} groupLocked={false} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /All inboxes/ }));
    expect(screen.getByRole("region", { name: "Inboxes" })).toBeInTheDocument();
    rerender(<FanListFilters {...filterProps} groupLocked />);
    expect(screen.queryByRole("region", { name: "Inboxes" })).toBeNull();

    rerender(
      <FanListBulkBar
        picked={[CHAT]}
        shownCount={1}
        listsAccountId="a1"
        onSelectAll={vi.fn()}
        onPickOnly={vi.fn()}
        onDone={vi.fn()}
        markChatsRead={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Add to lists/ }));
    expect(screen.getByRole("region", { name: "Add to lists" })).toBeInTheDocument();
    rerender(
      <FanListBulkBar
        picked={[]}
        shownCount={1}
        listsAccountId="a1"
        onSelectAll={vi.fn()}
        onPickOnly={vi.fn()}
        onDone={vi.fn()}
        markChatsRead={vi.fn()}
      />,
    );
    expect(screen.queryByRole("region", { name: "Add to lists" })).toBeNull();

    rerender(
      <TagCreatorsPicker accountId="a1" selected={[]} onChange={vi.fn()} disabled={false} messagesPro />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Tag other Creators" }));
    expect(await screen.findByRole("region", { name: "Tag other Creators" })).toBeInTheDocument();
    rerender(
      <TagCreatorsPicker accountId="a1" selected={[]} onChange={vi.fn()} disabled messagesPro />,
    );
    expect(screen.queryByRole("region", { name: "Tag other Creators" })).toBeNull();

    rerender(
      <TimedMessagePopover
        accountId="a1"
        fanId={201}
        canSend
        blocked={false}
        gifCount={0}
        disabled={false}
        onStart={vi.fn()}
        onPreset={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Timed message" }));
    expect(await screen.findByRole("region", { name: "Timed message" })).toBeInTheDocument();
    rerender(
      <TimedMessagePopover
        accountId="a1"
        fanId={201}
        canSend
        blocked={false}
        gifCount={0}
        disabled
        onStart={vi.fn()}
        onPreset={vi.fn()}
      />,
    );
    expect(screen.queryByRole("region", { name: "Timed message" })).toBeNull();
  });

  it("10. OpenInNewWindowMenu portals & clamps, PpvTimelineChart clamps tooltip, CreatorColumn menu closes on Escape", () => {
    const prevW = window.innerWidth;
    const prevH = window.innerHeight;
    Object.defineProperty(window, "innerWidth", { value: 390, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 844, configurable: true });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.getAttribute("data-testid") === "ctx-target") {
        return { top: 820, bottom: 840, left: 360, right: 388, width: 28, height: 20, x: 360, y: 820, toJSON: () => ({}) } as DOMRect;
      }
      if (this.getAttribute("role") === "tooltip") {
        return { top: 0, bottom: 48, left: 0, right: 200, width: 200, height: 48, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
      }
      return { top: 10, bottom: 40, left: 10, right: 40, width: 30, height: 30, x: 10, y: 10, toJSON: () => ({}) } as DOMRect;
    });
    try {
      const { container } = renderWithProviders(
        <>
          <OpenInNewWindowMenu href="/chat/a1/201">
            <button type="button" data-testid="ctx-target">Target</button>
          </OpenInNewWindowMenu>
          <PpvTimelineChart
            points={[
              {
                key: "p1",
                at: "2026-12-01T12:00:00Z",
                priceCents: 1500,
                bought: true,
                text: "Special video",
                counts: { photo: 1, video: 0, audio: 0, gif: 0 },
                thumbs: [],
              } as unknown as PpvPoint,
            ]}
            currency="USD"
            accountId="a1"
            loading={false}
            failed={false}
            onRetry={vi.fn()}
            hasOlder={false}
            fetching={false}
            onOpenMedia={vi.fn()}
          />
          <CreatorColumn
            accounts={[{ id: "a1", nickname: "Alpha", has_session: true, is_active: true } as AccountMeta]}
            value="a1"
            onChange={vi.fn()}
            headerMenu
          />
        </>,
      );

      fireEvent.contextMenu(screen.getByTestId("ctx-target"));
      const ctxMenu = screen.getByRole("region", { name: "Context menu" });
      expect(container).not.toContainElement(ctxMenu);
      expect(ctxMenu.parentElement).toBe(document.body);
      expect(ctxMenu).toHaveClass("fixed", POPUP_Z);
      expect(parseFloat(ctxMenu.style.left)).toBeLessThanOrEqual(390 - 8);
      expect(ctxMenu.style.top).toBe("");
      expect(parseFloat(ctxMenu.style.bottom)).toBeGreaterThanOrEqual(844 - 820);
      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("region", { name: "Context menu" })).toBeNull();

      const ppvBtn = screen.getByRole("button", { name: /Preview the/ });
      fireEvent.mouseEnter(ppvBtn.closest("div.absolute")!);
      const tip = screen.getByRole("tooltip");
      expect(parseFloat(tip.style.left)).toBeGreaterThanOrEqual(108);

      fireEvent.click(screen.getByRole("button", { name: "All Creators" }));
      expect(screen.getByRole("button", { name: "Alpha" })).toBeInTheDocument();
      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("button", { name: "Alpha" })).toBeNull();
    } finally {
      Object.defineProperty(window, "innerWidth", { value: prevW, configurable: true });
      Object.defineProperty(window, "innerHeight", { value: prevH, configurable: true });
    }
  });
});
