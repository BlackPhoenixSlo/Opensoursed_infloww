import { Suspense, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { renderWithProviders } from "@/test-utils";
import { fanListChips } from "./fanListChipSet";
import { FanListFilters, type ActiveChip } from "./FanListFilters";

const ALL = { kind: "builtin", key: "all" } as const;
const chipsFor = (platform: "onlyfans" | "fansly" | "fanvue", tipsEnabled = false) =>
  fanListChips({ platforms: [platform], tipsEnabled, pinnedFolderIds: [], active: ALL }).chips;

function renderFilters(props: Partial<Parameters<typeof FanListFilters>[0]> = {}) {
  const callbacks = {
    onActiveChange: vi.fn(), onOpenFolderPicker: vi.fn(), onRefresh: vi.fn(), onMarkAllRead: vi.fn(),
    onKeepDrawerOpenChange: vi.fn(), onBlurModeChange: vi.fn(), onCompactMediaChange: vi.fn(), onSortModeChange: vi.fn(),
    onOpenSplitInbox: vi.fn(), onGroupChange: vi.fn(), onModelGroupChange: vi.fn(), onSelectChats: vi.fn(),
  };
  renderWithProviders(
    <FanListFilters
      active={{ kind: "builtin", key: "all" }}
      unreadCount={0}
      activeCount={0}
      oweReplyCount={0}
      pinnedFolders={[]}
      showInboxSelector
      groupCount={1}
      group={null}
      inboxModels={null}
      fetching={false}
      markingAll={false}
      hasUnread
      keepDrawerOpen
      blurMode="off"
      compactMedia
      sortMode="recent"
      chips={chipsFor("onlyfans")}
      {...callbacks}
      {...props}
    />,
  );
  return callbacks;
}

afterEach(cleanup);

const filterRow = () => screen.getByRole("group", { name: "Inbox, settings and sort" });

describe("FanListFilters", () => {
  it.each([[0, null], [2, "2 unread in other inboxes"], [12, "9+ unread in other inboxes"]])(
    "%s unread elsewhere: hint %s", (n, text) => {
      renderFilters({ elsewhereUnread: n, group: 1, groupCount: 2 });
      expect(screen.queryByTestId("elsewhere-unread")?.textContent ?? null).toBe(text);
    });

  it("keeps the filter row on one line so a long sort label truncates instead of pushing refresh to a row of its own", () => {
    renderFilters({ sortMode: "spend" });
    expect(filterRow()).not.toHaveClass("flex-wrap");
    expect(screen.getByTestId("sort-label")).toHaveClass("min-w-0", "truncate");
    const inboxBtn = screen.getByRole("button", { name: "All inboxes" });
    expect(inboxBtn.parentElement).toHaveClass("min-w-24");
    expect(inboxBtn).toHaveClass("min-w-0");
    expect(screen.getByRole("button", { name: "Inbox settings" })).toHaveClass("shrink-0");
    const sortBtn = screen.getByRole("button", { name: "Sort: Amount spent" });
    expect(sortBtn).toHaveClass("shrink-0");
    expect(sortBtn.parentElement).toHaveClass("min-w-0");
    expect(screen.getByRole("button", { name: "Refresh inbox" }).parentElement).toHaveClass("shrink-0", "ml-auto");
  });

  it("renders the filter row's \"All inboxes\" selector, gear, sort control and refresh icon in that order, ahead of the chips", () => {
    renderFilters();

    expect(within(filterRow()).getAllByRole("button")).toEqual([
      screen.getByRole("button", { name: "All inboxes" }),
      screen.getByRole("button", { name: "Inbox settings" }),
      screen.getByRole("button", { name: "Sort: Newest first" }),
      screen.getByRole("button", { name: "Edit filter chips" }),
      screen.getByRole("button", { name: "Refresh inbox" }),
    ]);
    expect(filterRow().compareDocumentPosition(screen.getByRole("group", { name: "Fan List filters" })))
      .toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("with no split, the \"All inboxes\" selector's menu offers \"All inboxes\" as its only group entry, and choosing it closes the menu", async () => {
    const user = userEvent.setup();
    renderFilters();
    const selector = screen.getByRole("button", { name: "All inboxes" });
    expect(selector).toHaveAttribute("aria-expanded", "false");

    await user.click(selector);
    expect(selector).toHaveAttribute("aria-expanded", "true");
    const menu = screen.getByRole("region", { name: "Inboxes" });
    const groups = within(menu).getByRole("group", { name: "Inbox groups" });
    expect(within(groups).getAllByRole("button").map((b) => b.textContent)).toEqual(["All inboxes"]);

    await user.click(within(menu).getByRole("button", { name: "All inboxes" }));
    expect(screen.queryByRole("region", { name: "Inboxes" })).not.toBeInTheDocument();
  });

  it("offers an owner \"Split Inbox settings\" after \"All inboxes\", which closes the menu and opens the settings", async () => {
    const user = userEvent.setup();
    const { onOpenSplitInbox } = renderFilters();
    await user.click(screen.getByRole("button", { name: "All inboxes" }));
    const menu = screen.getByRole("region", { name: "Inboxes" });

    expect(within(menu).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["All inboxes", "Split Inbox settings"]);
    await user.click(within(menu).getByRole("button", { name: "Split Inbox settings" }));
    expect(onOpenSplitInbox).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("region", { name: "Inboxes" })).not.toBeInTheDocument();
  });

  it("does not offer \"Split Inbox settings\" to a chatter-only session", async () => {
    const user = userEvent.setup();
    renderFilters({ onOpenSplitInbox: null });
    await user.click(screen.getByRole("button", { name: "All inboxes" }));
    const menu = screen.getByRole("region", { name: "Inboxes" });

    expect(within(menu).queryByRole("button", { name: "Split Inbox settings" })).not.toBeInTheDocument();
    expect(within(menu).getAllByRole("button").map((b) => b.textContent)).toEqual(["All inboxes"]);
  });

  it("a chatter bound to a group sees only that group, locked: no menu, no \"All inboxes\"", async () => {
    const user = userEvent.setup();
    const { onGroupChange } = renderFilters({ groupCount: 3, group: 2, groupLocked: true, onOpenSplitInbox: null });
    const selector = screen.getByRole("button", { name: "Inbox 2" });
    expect(selector).toBeDisabled();
    await user.click(selector);
    expect(screen.queryByRole("region", { name: "Inboxes" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "All inboxes" })).not.toBeInTheDocument();
    expect(onGroupChange).not.toHaveBeenCalled();
  });

  it("with a count of 3, the selector's menu lists \"All inboxes\", \"Inbox 1\" to \"Inbox 3\", then \"Split Inbox settings\"; choosing a group reports it, and the label shows the chosen entry", async () => {
    const user = userEvent.setup();
    const { onGroupChange } = renderFilters({ groupCount: 3 });
    await user.click(screen.getByRole("button", { name: "All inboxes" }));
    const menu = screen.getByRole("region", { name: "Inboxes" });

    expect(within(menu).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["All inboxes", "Inbox 1", "Inbox 2", "Inbox 3", "Split Inbox settings"]);
    await user.click(within(menu).getByRole("button", { name: "Inbox 2" }));
    expect(onGroupChange).toHaveBeenCalledWith(2);
    expect(screen.queryByRole("region", { name: "Inboxes" })).not.toBeInTheDocument();
    cleanup();

    const chosen = renderFilters({ groupCount: 3, group: 2 });
    await user.click(within(filterRow()).getByRole("button", { name: "Inbox 2" }));
    await user.click(within(screen.getByRole("region", { name: "Inboxes" })).getByRole("button", { name: "All inboxes" }));
    expect(chosen.onGroupChange).toHaveBeenCalledWith(null);
  });

  it("with several models, \"Custom\" opens a per-model list: each model picks its own inbox, a model the owner set is locked, an unsplit one says so", async () => {
    const user = userEvent.setup();
    const onModelGroupChange = vi.fn();
    const { onGroupChange } = renderFilters({
      groupCount: 2, groupCustom: true, onModelGroupChange,
      inboxModels: [
        { accountId: "a", name: "Ann", groupCount: 2, pick: 1, locked: false, failed: false },
        { accountId: "b", name: "Bea", groupCount: 3, pick: 2, locked: true, failed: false },
        { accountId: "c", name: "Cat", groupCount: 1, pick: null, locked: false, failed: false },
        { accountId: "d", name: "Dee", groupCount: null, pick: 2, locked: false, failed: true },
      ],
    });
    await user.click(within(filterRow()).getByRole("button", { name: "Custom" }));
    const menu = screen.getByRole("region", { name: "Inboxes" });
    const custom = within(menu).getByRole("button", { name: "Custom" });
    expect(custom).toHaveAttribute("aria-expanded", "true");
    const perModel = within(menu).getByRole("list", { name: "Inbox per model" });

    const ann = within(perModel).getByRole("group", { name: "Ann" });
    expect(within(ann).getAllByRole("button").map((b) => b.textContent)).toEqual(["All", "1", "2"]);
    expect(within(ann).getByRole("button", { name: "1" })).toHaveAttribute("aria-pressed", "true");
    await user.click(within(ann).getByRole("button", { name: "2" }));
    expect(onModelGroupChange).toHaveBeenCalledWith("a", 2);
    await user.click(within(ann).getByRole("button", { name: "All" }));
    expect(onModelGroupChange).toHaveBeenLastCalledWith("a", null);

    const bea = within(perModel).getByRole("group", { name: "Bea" });
    expect(within(bea).getAllByRole("button").map((b) => b.textContent)).toEqual(["All", "1", "2", "3"]);
    expect(within(bea).getAllByRole("button").every((b) => (b as HTMLButtonElement).disabled)).toBe(true);
    expect(within(perModel).getByLabelText("Set by the owner")).toBeInTheDocument();
    expect(within(perModel).getByText("Not split")).toBeInTheDocument();

    expect(within(perModel).getByText("Couldn't load")).toBeInTheDocument();
    const dee = within(perModel).getByRole("group", { name: "Dee" });
    expect(within(dee).getAllByRole("button").map((b) => b.textContent)).toEqual(["All"]);
    await user.click(within(dee).getByRole("button", { name: "All" }));
    expect(onModelGroupChange).toHaveBeenLastCalledWith("d", null);
    expect(onGroupChange).not.toHaveBeenCalled();

    await user.click(custom);
    expect(within(menu).queryByRole("list", { name: "Inbox per model" })).not.toBeInTheDocument();
  });

  it("offers no \"Custom\" without a per-model list", async () => {
    const user = userEvent.setup();
    renderFilters({ groupCount: 2, inboxModels: null });
    await user.click(within(filterRow()).getByRole("button", { name: "All inboxes" }));
    expect(within(screen.getByRole("region", { name: "Inboxes" })).queryByRole("button", { name: "Custom" })).not.toBeInTheDocument();
  });

  it("hides the \"All inboxes\" selector when it is not to be shown (no Creators)", () => {
    renderFilters({ showInboxSelector: false });

    expect(screen.queryByRole("button", { name: /All inboxes/ })).not.toBeInTheDocument();
    expect(within(filterRow()).getAllByRole("button")).toEqual([
      screen.getByRole("button", { name: "Inbox settings" }),
      screen.getByRole("button", { name: "Sort: Newest first" }),
      screen.getByRole("button", { name: "Edit filter chips" }),
      screen.getByRole("button", { name: "Refresh inbox" }),
    ]);
  });

  it("the gear is icon-only and its menu lists Mark all as read, Select chats, Keep fan info panel open, both blur options, Compact media previews, and no Focus mode and no sort choice", async () => {
    const user = userEvent.setup();
    renderFilters();
    const gear = screen.getByRole("button", { name: "Inbox settings" });
    expect(gear).toHaveTextContent(/^$/);

    await user.click(gear);
    const menu = screen.getByRole("region", { name: "Inbox settings" });
    expect(within(menu).getAllByRole("button").map((b) => b.textContent)).toEqual(["✓Mark all as read", "☑Select chats"]);
    expect(within(menu).getAllByRole("checkbox").map((b) => b.closest("label")?.textContent)).toEqual([
      "Keep fan info panel open", "Blur images till hover", "Blur images constant", "Compact media previews",
    ]);
    expect(within(menu).queryByText(/Focus|Pause incoming|Hide chats with muted|Only in All/)).not.toBeInTheDocument();
    expect(within(menu).queryAllByRole("radio")).toEqual([]);
    expect(within(menu).queryByText(/Sort by|Newest first|Amount spent|Spend \+/)).not.toBeInTheDocument();
  });

  it("\"Select chats\" closes the gear and enters select mode", async () => {
    const user = userEvent.setup();
    const { onSelectChats } = renderFilters();
    await user.click(screen.getByRole("button", { name: "Inbox settings" }));
    await user.click(screen.getByRole("button", { name: /Select chats/ }));
    expect(onSelectChats).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("region", { name: "Inbox settings" })).not.toBeInTheDocument();
  });

  it("the sort control is an icon button the gear's size, named \"Sort: Newest first\" and at rest by default; its menu lists Sort by, then ✓ Newest first and the three extra orders (no divider between them), the extras each an Inflowwww extra; choosing one reports it and closes the menu", async () => {
    const user = userEvent.setup();
    const cb = renderFilters();
    const sort = within(filterRow()).getByRole("button", { name: "Sort: Newest first" });
    expect(sort).toHaveAttribute("title", "Sort: Newest first");
    expect(sort).toHaveTextContent(/^$/);
    expect(sort).toHaveAttribute("aria-pressed", "false");
    expect(sort).toHaveAttribute("aria-expanded", "false");
    const gear = screen.getByRole("button", { name: "Inbox settings" });
    for (const cls of gear.className.split(" ").filter((c) => /^(w-|h-|min-|md:min-|rounded|border$)/.test(c))) {
      expect(sort).toHaveClass(cls);
    }

    await user.click(sort);
    expect(sort).toHaveAttribute("aria-expanded", "true");
    const menu = screen.getByRole("region", { name: "Sort" });
    expect(Array.from(menu.children, (el) => el.textContent)).toEqual([
      "Sort by",
      "✓Newest first",
      "Amount spent",
      "Spend + unread on top unread → owe reply → idle",
      "Spend + recency spend × time-decay",
    ]);
    expect(within(menu).queryByRole("separator")).not.toBeInTheDocument();
    const entries = within(menu).getAllByRole("button");
    expect(entries.map((b) => b.textContent)).toEqual([
      "✓Newest first",
      "Amount spent",
      "Spend + unread on top unread → owe reply → idle",
      "Spend + recency spend × time-decay",
    ]);
    expect(entries.map((b) => b.getAttribute("aria-pressed"))).toEqual(["true", "false", "false", "false"]);
    expect(entries.map((b) => b.getAttribute("title"))).toEqual([
      null,
      "Inflowwww extra — Extra sort orders",
      "Inflowwww extra — Extra sort orders\nUnread → owe-reply → idle, spend desc within each tier",
      "Inflowwww extra — Extra sort orders\nSpend × decay. Half-life: idle 1h, owe-reply 2h, unread 3h. Below $3 effective, unread wins.",
    ]);

    await user.click(within(menu).getByRole("button", { name: /^Spend \+ recency/ }));
    expect(cb.onSortModeChange).toHaveBeenCalledTimes(1);
    expect(cb.onSortModeChange).toHaveBeenLastCalledWith("hybrid");
    expect(cb.onActiveChange).not.toHaveBeenCalled();
    expect(screen.queryByRole("region", { name: "Sort" })).not.toBeInTheDocument();

    await user.click(sort);
    await user.click(within(screen.getByRole("region", { name: "Sort" })).getByRole("button", { name: "Newest first" }));
    expect(cb.onSortModeChange).toHaveBeenLastCalledWith("recent");
  });

  it("on Unread / Unresponded the sort menu lists Oldest first right after Newest first; picking it reports it and the control stays at rest", async () => {
    const user = userEvent.setup();
    const cb = renderFilters({ oldestAllowed: true });
    await user.click(within(filterRow()).getByRole("button", { name: "Sort: Newest first" }));
    const menu = screen.getByRole("region", { name: "Sort" });
    expect(within(menu).getAllByRole("button").map((b) => b.textContent).slice(0, 2)).toEqual(["✓Newest first", "Oldest first"]);
    await user.click(within(menu).getByRole("button", { name: "Oldest first" }));
    expect(cb.onSortModeChange).toHaveBeenLastCalledWith("oldest");
    cleanup();

    renderFilters({ oldestAllowed: true, sortMode: "oldest" });
    const sort = within(filterRow()).getByRole("button", { name: "Sort: Oldest first" });
    expect(sort).toHaveAttribute("aria-pressed", "false");
    await user.click(sort);
    const marked = within(screen.getByRole("region", { name: "Sort" })).getAllByRole("button").filter((b) => b.textContent?.startsWith("✓"));
    expect(marked.map((b) => b.textContent)).toEqual(["✓Oldest first"]);
  });

  it("while an extra order is in force the sort control is active and named by it, and its menu's ✓ moves to that order", async () => {
    const user = userEvent.setup();
    for (const [mode, label] of [["spend", "Amount spent"], ["spend-unread", "Spend + unread on top"], ["hybrid", "Spend + recency"]] as const) {
      renderFilters({ sortMode: mode });
      const sort = within(filterRow()).getByRole("button", { name: `Sort: ${label}` });
      expect(sort).toHaveAttribute("title", `Sort: ${label}`);
      expect(sort).toHaveAttribute("aria-pressed", "true");
      expect(sort).toHaveClass("bg-accent", "text-white");

      await user.click(sort);
      const entries = within(screen.getByRole("region", { name: "Sort" })).getAllByRole("button");
      const marked = entries.filter((b) => b.textContent?.startsWith("✓"));
      expect(marked.map((b) => b.getAttribute("aria-pressed"))).toEqual(["true"]);
      expect(marked[0]).toHaveTextContent(new RegExp(`^✓${label.replace(/[+]/g, "\\+")}`));
      cleanup();
    }
  });

  it("closes the sort menu on Escape and on a pointer-down outside it, not on one inside it", async () => {
    const user = userEvent.setup();
    renderFilters();
    const menu = () => screen.queryByRole("region", { name: "Sort" });

    await user.click(screen.getByRole("button", { name: "Sort: Newest first" }));
    fireEvent.pointerDown(menu()!);
    expect(menu()).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(menu()).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Sort: Newest first" }));
    fireEvent.pointerDown(screen.getByRole("button", { name: "All" }));
    expect(menu()).not.toBeInTheDocument();
  });

  it("the refresh icon reports a refresh, and is disabled while the list is fetching", async () => {
    const cb = renderFilters();

    await userEvent.click(screen.getByRole("button", { name: "Refresh inbox" }));
    expect(cb.onRefresh).toHaveBeenCalledTimes(1);

    cleanup();
    renderFilters({ fetching: true });
    expect(screen.getByRole("button", { name: "Refresh inbox" })).toBeDisabled();
  });

  it("reports the filter of the chip that was clicked", async () => {
    const cb = renderFilters();

    await userEvent.click(screen.getByRole("button", { name: "Pinned" }));
    expect(cb.onActiveChange).toHaveBeenCalledTimes(1);
    expect(cb.onActiveChange).toHaveBeenLastCalledWith({ kind: "builtin", key: "pinned" });
  });

  it("renders All, Owe reply tagged as an extra, then Infloww's Priority, Unread, With Tips, Pinned and the folders in the same scroller, with no \"+\" Extras overflow and no emoji", () => {
    renderFilters({ pinnedFolders: [{ id: 700000001, name: "Fixture Folder" }] });

    const chipRow = screen.getByRole("group", { name: "Fan List filters" });
    const chips = within(chipRow).getAllByRole("button").map((b) => b.textContent);
    expect(chips).toEqual(["All", "Owe reply", "Priority", "Unread", "With Tips", "Pinned", "Folder Fixture Folder"]);
    expect(screen.queryByRole("button", { name: "Inflowwww extras" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /✎ Lists/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Priority" })).not.toHaveAttribute("title");
    expect(screen.getByRole("button", { name: "With Tips" })).not.toHaveAttribute("title");
    expect(screen.queryByRole("group", { name: "Chat folders" })).not.toBeInTheDocument();
  });

  it("With Tips reports OF's who_tipped filter and shows its count only while active", async () => {
    const cb = renderFilters({ activeCount: 2 });
    expect(screen.getByRole("button", { name: "With Tips" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "With Tips" }));
    expect(cb.onActiveChange).toHaveBeenLastCalledWith({ kind: "builtin", key: "who_tipped" });

    cleanup();
    renderFilters({ active: { kind: "builtin", key: "who_tipped" }, activeCount: 2 });
    expect(screen.getByRole("button", { name: "With Tips 2" })).toHaveAttribute("aria-pressed", "true");
  });

  it("the tabs show their own counts before they are tapped", () => {
    renderFilters({ tabCounts: { priority: 11, who_tipped: 1, pinned: 0 }, activeCount: 7 });
    expect(screen.getByRole("button", { name: /^Priority/ })).toHaveTextContent("Priority 11");
    expect(screen.getByRole("button", { name: "With Tips 1" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pinned" })).toBeInTheDocument();
  });

  it("a tab known to miss chats shows its count as a lower bound, and nothing at 0", () => {
    renderFilters({ tabCounts: { priority: 12, who_tipped: 1, pinned: 0, short: ["priority", "pinned"] } });
    expect(screen.getByRole("button", { name: "Priority 12+" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "With Tips 1" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pinned" })).toBeInTheDocument();
  });

  it("Unread with tips shows after Pinned only while the Creator has tips on, and reports OF's unread_tips filter", async () => {
    renderFilters();
    expect(screen.queryByRole("button", { name: "Unread with tips" })).not.toBeInTheDocument();

    cleanup();
    const cb = renderFilters({ chips: chipsFor("onlyfans", true) });
    const chips = within(screen.getByRole("group", { name: "Fan List filters" })).getAllByRole("button").map((b) => b.textContent);
    expect(chips.slice(4, 7)).toEqual(["With Tips", "Pinned", "Unread with tips"]);
    await userEvent.click(screen.getByRole("button", { name: "Unread with tips" }));
    expect(cb.onActiveChange).toHaveBeenLastCalledWith({ kind: "builtin", key: "unread_tips" });

    cleanup();
    renderFilters({ chips: chipsFor("onlyfans", true), active: { kind: "builtin", key: "unread_tips" }, activeCount: 3 });
    expect(screen.getByRole("button", { name: "Unread with tips 3" })).toHaveAttribute("aria-pressed", "true");
  });

  it.each(["fansly", "fanvue"] as const)("a %s scope keeps All, Owe reply and Unread, with no Pinned, With Tips, Unread with tips or Priority", (p) => {
    renderFilters({ chips: chipsFor(p, true) });
    const chips = within(screen.getByRole("group", { name: "Fan List filters" })).getAllByRole("button").map((b) => b.textContent);
    expect(chips).toEqual(["All", "Owe reply", "Unread"]);
  });

  it("shows the Unread count in a corner badge, no badge on All, and Pinned and Priority counts only while active", () => {
    renderFilters({ unreadCount: 4, activeCount: 7 });
    expect(screen.getByRole("button", { name: "All" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Unread 4" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pinned" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Priority" })).toBeInTheDocument();

    cleanup();
    renderFilters({ active: { kind: "builtin", key: "pinned" }, unreadCount: 4, activeCount: 7 });
    expect(screen.getByRole("button", { name: "Unread 4" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pinned 7" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Priority" })).toBeInTheDocument();

    cleanup();
    renderFilters({ active: { kind: "builtin", key: "priority" }, unreadCount: 0, activeCount: 7 });
    expect(screen.getByRole("button", { name: "Unread" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pinned" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Priority 7" })).toBeInTheDocument();
  });

  it("with an age the Unread chip reads \"Unread 12 as of 4 min\", its title the long form, and no live region on it or around it; without one, today's chip", () => {
    const title = "As of 4 min ago: 1 of 10 Creators not refreshed within its Cycle";
    renderFilters({ unreadCount: 12, unreadAge: { text: "as of 4 min", title } });
    const chip = screen.getByRole("button", { name: "Unread 12 as of 4 min" });
    expect(chip).toHaveAttribute("title", title);
    expect(chip.textContent).toContain("as of 4 min");
    expect(chip.closest("[aria-live]")).toBeNull();
    expect(chip.querySelector("[aria-live]")).toBeNull();
    expect(screen.getByRole("button", { name: "Pinned" })).not.toHaveAttribute("title");

    cleanup();
    renderFilters({ unreadCount: 0, unreadAge: { text: "as of 2 min", title } });
    expect(screen.getByRole("button", { name: "Unread as of 2 min" })).toHaveAttribute("title", title);

    cleanup();
    renderFilters({ unreadCount: 12, unreadAge: null });
    const plain = screen.getByRole("button", { name: "Unread 12" });
    expect(plain).not.toHaveAttribute("title");
    expect(plain.textContent).not.toContain("as of");
  });

  it("the Owe reply chip follows All with its count always in the amber badge and the Inflowwww extra tooltip, and reports Owe reply", async () => {
    const cb = renderFilters({ oweReplyCount: 3 });
    const chipRow = screen.getByRole("group", { name: "Fan List filters" });
    const oweReply = within(chipRow).getByRole("button", { name: "Owe reply 3" });
    expect(within(chipRow).getAllByRole("button").indexOf(oweReply)).toBe(1);
    expect(oweReply).toHaveAttribute("title",
      "Inflowwww extra — Owe reply\nRead chats where the fan wrote last and we haven't replied. Unread chats are under Unread.");
    expect(oweReply).toHaveAttribute("aria-pressed", "false");
    expect(within(oweReply).getByText("3")).toHaveClass("bg-warn");

    await userEvent.click(oweReply);
    expect(cb.onActiveChange).toHaveBeenCalledTimes(1);
    expect(cb.onActiveChange).toHaveBeenLastCalledWith({ kind: "builtin", key: "owe-reply" });
  });

  it("marks the Owe reply chip active while Owe reply is the active filter, its amber count unchanged", () => {
    renderFilters({ active: { kind: "builtin", key: "owe-reply" }, oweReplyCount: 3, activeCount: 9 });
    const oweReply = screen.getByRole("button", { name: "Owe reply 3" });
    expect(oweReply).toHaveAttribute("aria-pressed", "true");
    expect(within(oweReply).getByText("3")).toHaveClass("bg-warn");
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "false");

    cleanup();
    renderFilters({ oweReplyCount: 0 });
    expect(screen.getByRole("button", { name: "Owe reply" })).toHaveAttribute("aria-pressed", "false");
  });

  it("reports the folder of the folder chip that was clicked", async () => {
    const cb = renderFilters({ pinnedFolders: [{ id: 700000001, name: "Fixture Folder" }] });

    await userEvent.click(screen.getByRole("button", { name: "Folder Fixture Folder" }));
    expect(cb.onActiveChange).toHaveBeenCalledTimes(1);
    expect(cb.onActiveChange).toHaveBeenLastCalledWith({ kind: "folder", listId: "700000001" });
  });

  it("renders the pinned folders as plain chips showing only the name (Infloww's list chip), and the filter row's pencil opens the folder picker", async () => {
    const cb = renderFilters({
      pinnedFolders: [{ id: 700000001, name: "Fixture Folder" }, { id: 700000002, name: "Second Fixture Folder" }],
    });
    const chipRow = screen.getByRole("group", { name: "Fan List filters" });

    expect(within(chipRow).getAllByRole("button").slice(5)).toEqual([
      screen.getByRole("button", { name: "Pinned" }),
      screen.getByRole("button", { name: "Folder Fixture Folder" }),
      screen.getByRole("button", { name: "Folder Second Fixture Folder" }),
    ]);
    for (const name of ["Fixture Folder", "Second Fixture Folder"]) {
      const chip = within(chipRow).getByRole("button", { name: `Folder ${name}` });
      expect(within(chip).queryByRole("img")).not.toBeInTheDocument();
      expect(within(chip).getByText("Folder")).toHaveClass("sr-only");
    }
    expect(chipRow).not.toHaveTextContent("📂");

    await userEvent.click(within(filterRow()).getByRole("button", { name: "Edit filter chips" }));
    expect(cb.onOpenFolderPicker).toHaveBeenCalledTimes(1);
    expect(cb.onActiveChange).not.toHaveBeenCalled();
  });

  it("offers \"Edit filter chips\" in the filter row, not in the gear menu, with or without lists", async () => {
    const chipTexts = () => within(screen.getByRole("group", { name: "Fan List filters" })).getAllByRole("button").map((b) => b.textContent);
    renderFilters();
    expect(within(filterRow()).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual([
      "All inboxes", "Inbox settings", "Sort: Newest first", "Edit filter chips", "Refresh inbox",
    ]);
    await userEvent.click(within(filterRow()).getByRole("button", { name: "Inbox settings" }));
    expect(within(screen.getByRole("region", { name: "Inbox settings" })).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "✓Mark all as read", "☑Select chats",
    ]);
    expect(chipTexts()).toEqual(["All", "Owe reply", "Priority", "Unread", "With Tips", "Pinned"]);

    cleanup();
    renderFilters({ pinnedFolders: [{ id: 700000001, name: "Fixture Folder" }] });
    expect(chipTexts()).toEqual(["All", "Owe reply", "Priority", "Unread", "With Tips", "Pinned", "Folder Fixture Folder"]);
  });

  it("the row follows the saved chip order and leaves hidden chips out; All stays first", () => {
    localStorage.setItem("chatterly:fan-list-chips", JSON.stringify({ order: ["list:7", "unread", "all"], hidden: ["priority", "all"] }));
    renderFilters({ pinnedFolders: [{ id: 7, name: "VIP" }] });
    const row = within(screen.getByRole("group", { name: "Fan List filters" }));
    expect(row.getAllByRole("button").map((b) => b.textContent)).toEqual(["All", "Owe reply", "Folder VIP", "Unread", "With Tips", "Pinned"]);
    localStorage.clear();
  });

  it("re-clicking the active folder chip clears it back to All", async () => {
    const folders = [{ id: 700000001, name: "Fixture Folder" }, { id: 700000002, name: "Second Fixture Folder" }];
    const cb = renderFilters({ pinnedFolders: folders, active: { kind: "folder", listId: "700000001" } });
    expect(screen.getByRole("button", { name: "Folder Fixture Folder" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Folder Second Fixture Folder" })).toHaveAttribute("aria-pressed", "false");

    await userEvent.click(screen.getByRole("button", { name: "Folder Fixture Folder" }));
    expect(cb.onActiveChange).toHaveBeenCalledTimes(1);
    expect(cb.onActiveChange).toHaveBeenLastCalledWith({ kind: "builtin", key: "all" });

    await userEvent.click(screen.getByRole("button", { name: "Folder Second Fixture Folder" }));
    expect(cb.onActiveChange).toHaveBeenCalledTimes(2);
    expect(cb.onActiveChange).toHaveBeenLastCalledWith({ kind: "folder", listId: "700000002" });
  });

  it("clamps the Custom inbox menu maxHeight to the visible .h-chat / viewport bottom and updates on resize", async () => {
    const user = userEvent.setup();
    const models = Array.from({ length: 16 }, (_, i) => ({
      accountId: `m${i}`,
      name: `Model ${i + 1}`,
      groupCount: i % 5 === 0 ? 2 : 1,
      pick: i % 5 === 0 ? 1 : null,
      locked: false,
      failed: false,
    }));
    let innerH = 774;
    let chatBottom = 774;
    const anchorBottom = 256;

    const origInnerHeight = Object.getOwnPropertyDescriptor(window, "innerHeight");
    const origVisualViewport = Object.getOwnPropertyDescriptor(window, "visualViewport");
    Object.defineProperty(window, "innerHeight", { configurable: true, get: () => innerH });
    Object.defineProperty(window, "visualViewport", { configurable: true, value: null });

    const rectSpy = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.classList.contains("h-chat")) {
        return { top: 0, bottom: chatBottom, left: 0, right: 400, width: 400, height: chatBottom, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
      }
      if (this.classList.contains("relative") && this.classList.contains("flex-1")) {
        return { top: 222, bottom: anchorBottom, left: 11, right: 200, width: 189, height: 34, x: 11, y: 222, toJSON: () => ({}) } as DOMRect;
      }
      return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });

    try {
      renderWithProviders(
        <div className="h-chat">
          <FanListFilters
            active={{ kind: "builtin", key: "all" }}
            unreadCount={0}
            activeCount={0}
            oweReplyCount={0}
            pinnedFolders={[]}
            showInboxSelector
            groupCount={2}
            group={null}
            groupCustom
            inboxModels={models}
            fetching={false}
            markingAll={false}
            hasUnread
            keepDrawerOpen
            blurMode="off"
            compactMedia
            sortMode="recent"
            chips={chipsFor("onlyfans")}
            onActiveChange={vi.fn()}
            onOpenFolderPicker={vi.fn()}
            onRefresh={vi.fn()}
            onMarkAllRead={vi.fn()}
            onKeepDrawerOpenChange={vi.fn()}
            onBlurModeChange={vi.fn()}
            onCompactMediaChange={vi.fn()}
            onSortModeChange={vi.fn()}
            onOpenSplitInbox={vi.fn()}
            onGroupChange={vi.fn()}
            onModelGroupChange={vi.fn()}
            onSelectChats={vi.fn()}
          />
        </div>,
      );

      await user.click(within(filterRow()).getByRole("button", { name: "Custom" }));
      const menu = screen.getByRole("region", { name: "Inboxes" });
      expect(menu).toHaveClass("z-50");
      expect(menu.style.maxHeight).toBe("min(72vh, 502px)");

      innerH = 800;
      chatBottom = 700;
      fireEvent(window, new Event("resize"));
      expect(menu.style.maxHeight).toBe("min(72vh, 428px)");

      innerH = 667;
      chatBottom = 667;
      fireEvent(window, new Event("resize"));
      expect(menu.style.maxHeight).toBe("min(72vh, 395px)");
    } finally {
      rectSpy.mockRestore();
      if (origInnerHeight) Object.defineProperty(window, "innerHeight", origInnerHeight);
      if (origVisualViewport) Object.defineProperty(window, "visualViewport", origVisualViewport);
    }
  });

  it("marks a clicked filter chip pending, not active, until the parent list update commits", async () => {
    let release!: () => void;
    let blocked = true;
    const gate = new Promise<void>((r) => { release = () => { blocked = false; r(); }; });
    function List({ chip }: { chip: ActiveChip }) {
      if (chip.kind === "builtin" && chip.key === "unread" && blocked) throw gate;
      return <div data-testid="list">{chip.kind === "builtin" ? chip.key : chip.listId}</div>;
    }
    function Host() {
      const [active, setActive] = useState<ActiveChip>(ALL);
      return (
        <>
          <FanListFilters
            active={active}
            onActiveChange={setActive}
            unreadCount={2}
            activeCount={0}
            oweReplyCount={0}
            pinnedFolders={[]}
            showInboxSelector={false}
            groupCount={1}
            group={null}
            inboxModels={null}
            fetching={false}
            markingAll={false}
            hasUnread
            keepDrawerOpen
            blurMode="off"
            compactMedia
            sortMode="recent"
            chips={chipsFor("onlyfans")}
            onOpenFolderPicker={vi.fn()}
            onRefresh={vi.fn()}
            onMarkAllRead={vi.fn()}
            onKeepDrawerOpenChange={vi.fn()}
            onBlurModeChange={vi.fn()}
            onCompactMediaChange={vi.fn()}
            onSortModeChange={vi.fn()}
            onOpenSplitInbox={vi.fn()}
            onGroupChange={vi.fn()}
            onModelGroupChange={vi.fn()}
            onSelectChats={vi.fn()}
          />
          <Suspense fallback={<div data-testid="fallback">loading</div>}>
            <List chip={active} />
          </Suspense>
        </>
      );
    }
    renderWithProviders(<Host />);
    const unread = screen.getByRole("button", { name: /Unread/ });
    fireEvent.click(unread);
    expect(unread).toHaveAttribute("aria-pressed", "false");
    expect(unread).toHaveAttribute("data-pending", "true");
    expect(unread).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("list")).toHaveTextContent("all");
    expect(screen.queryByTestId("fallback")).toBeNull();
    await act(async () => { release(); await gate; });
    expect(screen.getByTestId("list")).toHaveTextContent("unread");
    expect(unread).toHaveAttribute("aria-pressed", "true");
    expect(unread).not.toHaveAttribute("data-pending");
  });
});

describe("FanListFilters chip order", () => {
  it("leads with Infloww's All, Priority, Unread, With Tips, then our extra chips and pinned folders", () => {
    renderFilters({
      chips: { priority: true, pinned: true, who_tipped: true, unread_tips: true },
      pinnedFolders: [{ id: 7, name: "Whales" }] as Parameters<typeof FanListFilters>[0]["pinnedFolders"],
    });
    const row = screen.getByRole("group", { name: "Fan List filters" });
    expect(within(row).getAllByRole("button").map((b) => b.textContent?.replace(/\d+$/, "").trim())).toEqual([
      "All", "Owe reply", "Priority", "Unread", "With Tips", "Pinned", "Unread with tips", "Folder Whales",
    ]);
  });
});
