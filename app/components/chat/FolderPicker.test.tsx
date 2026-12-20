import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { renderWithProviders } from "@/test-utils";

import type { ChatFolder } from "@/hooks/useChatFolders";

const rows = vi.hoisted(() => ({ list: [] as ChatFolder[] }));
vi.mock("@/hooks/useChatFolders", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useChatFolders")>()),
  useAllChatFolders: () => ({ data: rows.list, isFetching: false, isError: false, error: null }),
  usePinChatFolder: () => ({ mutate: vi.fn(), isPending: false }),
}));

import { FolderPicker } from "./FolderPicker";

afterEach(cleanup);

describe("FolderPicker", () => {
  it("offers a pin toggle only for lists the platform can pin", () => {
    rows.list = [
      { id: 1, name: "Pinnable", isPinnedToChat: false, canPinnedToChat: true },
      { id: 2, name: "Legacy", isPinnedToChat: true },
      { id: 3, name: "Fanvue list", isPinnedToChat: false, canPinnedToChat: false },
    ];
    renderWithProviders(<FolderPicker accountId="acct" onClose={() => {}} />);
    expect(screen.getAllByRole("checkbox").map((c) => c.closest("label")?.textContent)).toEqual(["Pinnable0", "Legacy0"]);
    expect(screen.queryByText("Fanvue list")).toBeNull();
  });

  it("a creator whose lists are all unpinnable sees the empty line", () => {
    rows.list = [{ id: 3, name: "Fanvue list", isPinnedToChat: false, canPinnedToChat: false }];
    renderWithProviders(<FolderPicker accountId="acct" onClose={() => {}} />);
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByText(/No pinnable lists yet/)).toBeInTheDocument();
  });

  it("exposes dialog semantics, locks body scroll, traps Tab, and consumes Escape", async () => {
    rows.list = [{ id: 1, name: "Pinnable", isPinnedToChat: false, canPinnedToChat: true }];
    const onClose = vi.fn();
    const { unmount } = renderWithProviders(
      <>
        <button type="button">Outside</button>
        <FolderPicker accountId="acct" onClose={onClose} />
      </>,
    );
    const dialog = screen.getByRole("dialog", { name: "Pin folders to chat sidebar" });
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
