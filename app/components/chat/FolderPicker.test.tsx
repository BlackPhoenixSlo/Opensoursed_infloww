import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen } from "@testing-library/react";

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
});
