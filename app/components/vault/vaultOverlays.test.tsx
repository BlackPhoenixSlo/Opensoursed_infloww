import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { renderWithProviders } from "@/test-utils";
import VaultItemModal from "./VaultItemModal";
import VaultInternalFoldersModal from "./VaultInternalFoldersModal";
import { VaultTour } from "./VaultTour";

vi.mock("@/components/vault/VaultItemEditor", () => ({
  VaultItemEditor: () => <div>Editor</div>,
}));
vi.mock("@/components/vault/VaultPreviewMedia", () => ({
  default: () => null,
}));
vi.mock("@/components/vault/VaultSelectionBar", () => ({
  VaultDeleteButton: () => null,
}));
vi.mock("@/hooks/useInternalFolders", () => ({
  useInternalFolders: () => ({ data: [], isLoading: false, isError: false, error: null }),
  useInternalFolderMedia: () => ({
    items: [],
    hasMore: false,
    isLoading: false,
    isFetchingNextPage: false,
    isError: false,
    error: null,
    loadMore: vi.fn(),
  }),
  invalidateInternalFolders: vi.fn(),
  internalFolders: {},
}));
vi.mock("@/hooks/useVaultCache", () => ({
  useMirrorItems: () => ({
    items: [],
    hasMore: false,
    isLoading: false,
    isFetchingNextPage: false,
    isError: false,
    error: null,
    loadMore: vi.fn(),
  }),
}));

afterEach(cleanup);

describe("vault overlays scroll lock and focus", () => {
  it("VaultItemModal locks body scroll while open", () => {
    const { unmount } = render(
      <VaultItemModal
        media={{ id: 1, type: "photo" } as never}
        accountId="acct-1"
        prev={null}
        next={null}
        onStep={vi.fn()}
        onClose={vi.fn()}
        onEscape={vi.fn()}
        keysOff={false}
        onExpand={vi.fn()}
        onSaved={vi.fn()}
        describeSlot={null}
      />,
    );
    expect(document.body.style.overflowY).toBe("hidden");
    unmount();
    expect(document.body.style.overflowY).toBe("");
  });

  it("VaultInternalFoldersModal locks body scroll while open", () => {
    const { unmount } = renderWithProviders(
      <VaultInternalFoldersModal accountId="acct-1" onClose={vi.fn()} />,
    );
    expect(document.body.style.overflowY).toBe("hidden");
    unmount();
    expect(document.body.style.overflowY).toBe("");
  });

  it("VaultTour focuses dialog, traps Tab, and closes on Escape", async () => {
    const onClose = vi.fn();
    render(
      <>
        <button type="button" id="tour-target">Target</button>
        <VaultTour
          steps={[{ target: "#tour-target", title: "Step 1", content: "Details" }]}
          variant="guide"
          placement="right"
          onClose={onClose}
        />
      </>,
    );
    const dialog = screen.getByRole("dialog", { name: "Guided tour" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveFocus();
    for (let i = 0; i < 4; i++) {
      await userEvent.tab();
      expect(dialog).toContainElement(document.activeElement as HTMLElement);
    }
    const notPrevented = fireEvent.keyDown(document, { key: "Escape" });
    expect(notPrevented).toBe(false);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
