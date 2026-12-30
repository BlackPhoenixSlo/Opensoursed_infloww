import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { renderWithProviders } from "@/test-utils";

import type { ChatFolder } from "@/hooks/useChatFolders";

const rows = vi.hoisted(() => ({ list: [] as ChatFolder[] }));
const mutate = vi.hoisted(() => vi.fn());
const readLists = vi.hoisted(() => vi.fn());
vi.mock("@/hooks/useChatFolders", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useChatFolders")>()),
  useAllChatFolders: (accountId: string | null) => {
    readLists(accountId);
    return { data: rows.list, isFetching: false, isError: false, error: null };
  },
  usePinChatFolder: () => ({ mutate, isPending: false }),
}));
vi.mock("@/hooks/useCan", async (orig) => ({ ...(await orig<typeof import("@/hooks/useCan")>()), useCan: () => true }));

import { FolderPicker } from "./FolderPicker";

const CHIPS = { priority: true, who_tipped: true, pinned: true, unread_tips: false };
const chipNames = () => within(screen.getByRole("list", { name: "Chips" })).getAllByRole("checkbox").map((c) => c.closest("label")?.textContent);
const saved = () => JSON.parse(localStorage.getItem("chatterly:fan-list-chips") ?? "null");

afterEach(() => { cleanup(); localStorage.clear(); mutate.mockClear(); });

describe("FolderPicker", () => {
  it("offers a pin toggle only for lists the platform can pin", () => {
    rows.list = [
      { id: 1, name: "Pinnable", isPinnedToChat: false, canPinnedToChat: true },
      { id: 2, name: "Legacy", isPinnedToChat: true },
      { id: 3, name: "Fanvue list", isPinnedToChat: false, canPinnedToChat: false },
    ];
    renderWithProviders(<FolderPicker chips={CHIPS} accountId="acct" onClose={() => {}} />);
    expect(chipNames()).toEqual(["Owe reply", "Priority", "Unread", "With Tips", "Pinned", "Legacy0", "Fanvue list0"]);
    const lists = within(screen.getByRole("region", { name: "Lists" }));
    expect(lists.getAllByRole("checkbox").map((c) => c.closest("label")?.textContent)).toEqual(["Pinnable0"]);
    fireEvent.click(lists.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("checkbox", { name: /^Legacy/ }));
    expect(mutate.mock.calls).toEqual([[{ listId: 1, pinned: true }], [{ listId: 2, pinned: false }]]);
    fireEvent.click(screen.getByRole("checkbox", { name: /^Fanvue list/ }));
    expect(mutate).toHaveBeenCalledTimes(2);
    expect(saved().hidden).toEqual(["list:3"]);
  });

  it("opened before the accounts load, it takes the first Creator known and keeps it when the order changes", () => {
    rows.list = [];
    const { rerender } = renderWithProviders(<FolderPicker chips={CHIPS} accountId={null} onClose={() => {}} />);
    expect(readLists).toHaveBeenLastCalledWith(null);
    rerender(<FolderPicker chips={CHIPS} accountId="acct" onClose={() => {}} />);
    expect(readLists).toHaveBeenLastCalledWith("acct");
    rerender(<FolderPicker chips={CHIPS} accountId="other" onClose={() => {}} />);
    expect(readLists).toHaveBeenLastCalledWith("acct");
  });

  it("a creator whose lists are all unpinnable sees the empty line", () => {
    rows.list = [{ id: 3, name: "Fanvue list", isPinnedToChat: false, canPinnedToChat: false }];
    renderWithProviders(<FolderPicker chips={CHIPS} accountId="acct" onClose={() => {}} />);
    expect(within(screen.getByRole("region", { name: "Lists" })).queryByRole("checkbox")).toBeNull();
    expect(screen.getByText(/No pinnable lists yet/)).toBeInTheDocument();
  });

  it("arrows move a chip, hide and show keep its place, and the ends are disabled", () => {
    rows.list = [];
    renderWithProviders(<FolderPicker chips={CHIPS} accountId="acct" onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Move Pinned up" }));
    fireEvent.click(screen.getByRole("button", { name: "Move Owe reply down" }));
    expect(chipNames()).toEqual(["Priority", "Owe reply", "Unread", "Pinned", "With Tips"]);
    expect(screen.getByRole("button", { name: "Move Priority up" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move With Tips down" })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Pinned" }));
    expect(screen.getByRole("checkbox", { name: "Pinned" })).not.toBeChecked();
    expect(chipNames()[3]).toBe("Pinned");
    fireEvent.click(screen.getByRole("checkbox", { name: "Pinned" }));
    expect(saved().hidden).toEqual([]);
  });

  it("exposes dialog semantics, locks body scroll, traps Tab, and consumes Escape", async () => {
    rows.list = [{ id: 1, name: "Pinnable", isPinnedToChat: false, canPinnedToChat: true }];
    const onClose = vi.fn();
    const { unmount } = renderWithProviders(
      <>
        <button type="button">Outside</button>
        <FolderPicker chips={CHIPS} accountId="acct" onClose={onClose} />
      </>,
    );
    const dialog = screen.getByRole("dialog", { name: "Edit filter chips" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(document.body.style.overflowY).toBe("hidden");
    expect(dialog).toHaveFocus();
    for (let i = 0; i < 4; i++) {
      await userEvent.tab();
      expect(dialog).toContainElement(document.activeElement as HTMLElement);
    }
    const notPrevented = fireEvent.keyDown(document, { key: "Escape" });
    expect(notPrevented).toBe(false);
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    expect(document.body.style.overflowY).toBe("");
  });
});
