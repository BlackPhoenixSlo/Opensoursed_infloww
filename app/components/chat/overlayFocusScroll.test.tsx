import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { renderWithProviders } from "@/test-utils";
import type { OFMedia } from "@/lib/relay";
import { MediaLightbox as MessageMediaLightbox } from "./MessageMediaLightbox";
import { MediaLightbox as SalesMediaLightbox } from "./FanDrawerSalesView";
import { ChatGallery } from "./ChatGallery";
import { FanListHeader } from "./FanListHeader";
import { SplitInbox } from "./SplitInboxDialog";

vi.mock("@/hooks/useFanChatMedia", () => ({
  useFanChatMedia: () => ({
    data: { pages: [] },
    isLoading: false,
    isFetching: false,
    isError: false,
    error: null,
    hasNextPage: false,
    isFetchingNextPage: false,
    fetchNextPage: vi.fn(),
    refetch: vi.fn(),
  }),
}));
vi.mock("@/hooks/useSplitInbox", () => ({
  isSplitInboxStaleGroup: () => false,
  SplitInboxWriteError: class extends Error {},
  useSplitInboxes: () => ({ splits: [], save: { mutate: vi.fn(), isPending: false } }),
}));
vi.mock("@/hooks/useAccounts", () => ({
  useUngroupedPlatformAccounts: () => [],
}));
vi.mock("@/hooks/useRoster", () => ({
  useRoster: () => ({ data: [] }),
}));
vi.mock("@/components/shell/HeaderCreate", () => ({
  CreateMessageButton: () => null,
}));

afterEach(cleanup);

const MEDIA: OFMedia = {
  id: 1,
  type: "photo",
  url: "https://cdn.example.com/p.jpg",
};

describe("chat overlay focus, scroll lock, Escape, and sizing", () => {
  it("MessageMediaLightbox traps Tab, locks body scroll, and consumes Escape", async () => {
    const onClose = vi.fn();
    const { unmount } = render(
      <>
        <button type="button">Outside</button>
        <MessageMediaLightbox
          items={[MEDIA]}
          accountId="acct-1"
          index={0}
          locked={false}
          onClose={onClose}
          onIndex={vi.fn()}
        />
      </>,
    );
    const dialog = screen.getByRole("dialog");
    expect(document.body.style.overflowY).toBe("hidden");
    expect(dialog).toHaveFocus();
    await userEvent.tab();
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    const notPrevented = fireEvent.keyDown(document, { key: "Escape" });
    expect(notPrevented).toBe(false);
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    expect(document.body.style.overflowY).toBe("");
  });

  it("FanDrawerSalesView MediaLightbox traps Tab, locks body scroll, and consumes Escape", async () => {
    const onClose = vi.fn();
    const { unmount } = render(
      <>
        <button type="button">Outside</button>
        <SalesMediaLightbox
          media={{ proxiedUrl: "https://cdn.example.com/p.jpg", isVideo: false }}
          onClose={onClose}
        />
      </>,
    );
    const dialog = screen.getByRole("dialog", { name: "Media" });
    expect(document.body.style.overflowY).toBe("hidden");
    expect(dialog).toHaveFocus();
    await userEvent.tab();
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    const notPrevented = fireEvent.keyDown(document, { key: "Escape" });
    expect(notPrevented).toBe(false);
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    expect(document.body.style.overflowY).toBe("");
  });

  it("ChatGallery locks body scroll while open", () => {
    const { unmount } = renderWithProviders(
      <ChatGallery accountId="acct-1" fanId={7} onClose={vi.fn()} />,
    );
    expect(document.body.style.overflowY).toBe("hidden");
    unmount();
    expect(document.body.style.overflowY).toBe("");
  });

  it("FanSearchBox Escape stops propagation before closing", () => {
    const parentKeyDown = vi.fn();
    render(
      <div onKeyDown={parentKeyDown}>
        <FanListHeader
          title="Fans"
          creatorId="acct-1"
          scopePlatforms={["onlyfans"]}
          accounts={[]}
          query=""
          debounceMs={0}
          onQueryChange={vi.fn()}
        />
      </div>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    const input = screen.getByPlaceholderText("Search…");
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByPlaceholderText("Search…")).toBeNull();
    expect(parentKeyDown).not.toHaveBeenCalled();
  });

  it("SplitInboxDialog takes focus and closes on Escape", () => {
    const onClose = vi.fn();
    renderWithProviders(
      <SplitInbox accountIds={["acct-1"]} scope="model" open onClose={onClose} fans={[]} />,
    );
    const dialog = screen.getByRole("dialog", { name: "Split Inbox settings" });
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});
