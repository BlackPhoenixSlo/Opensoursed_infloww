import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

const roster = vi.hoisted(() => ({ list: [{ id: "acc-a", nickname: "Creator A", platform: "onlyfans" }] }));
vi.mock("@/hooks/useAccounts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useAccounts")>()),
  useActiveAccounts: () => roster.list,
  useReportAccounts: () => roster.list,
}));
const rowLoading = vi.hoisted(() => ({ on: false }));
vi.mock("@/hooks/useAccountRow", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/hooks/useAccountRow")>();
  const useAccountRow = (id: string | null) => (rowLoading.on ? undefined : id ? roster.list.find((a) => a.id === id) ?? null : null);
  return { ...actual, useAccountRow, useAccountCan: (id: string | null, cap: never) => actual.rowCan(useAccountRow(id) as never, cap) };
});
vi.mock("@/hooks/usePosts", async (importOriginal) => {
  const feed = {
    data: { pages: [{ posts: [{ id: 11, text: "a wall post", media: [], price: 0 }], hasMore: false, nextCursor: null }] },
    isPending: false, isError: false, isFetching: false, refetch: () => {},
  };
  return { ...(await importOriginal<typeof import("@/hooks/usePosts")>()), useMyFeed: () => feed };
});
vi.mock("@/components/compose/PostComposer", () => ({
  PostComposer: ({ open, defaultAccountId }: { open: boolean; defaultAccountId?: string | null }) =>
    (open ? <div role="dialog" aria-label="New post" data-account={defaultAccountId ?? ""} /> : null),
}));
const nav = vi.hoisted(() => ({ search: "" }));
vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()),
  useSearchParams: () => new URLSearchParams(nav.search),
}));
vi.mock("@/components/messages/EditPostModal", () => ({
  default: ({ post }: { post: unknown }) => (post ? <div role="dialog" aria-label="Edit post" /> : null),
}));

import MyFeedTab from "@/components/messages/MyFeedTab";
import { renderWithProviders } from "@/test-utils";
import { CAPS_PENDING_REASON } from "@/lib/capabilityPresentation";

afterEach(() => {
  cleanup();
  nav.search = "";
  rowLoading.on = false;
  roster.list = [{ id: "acc-a", nickname: "Creator A", platform: "onlyfans" }];
});

describe("My Feed — New post and Edit on a Creator that can't post", () => {
  it.each([
    ["fanvue", "Not yet checked on Fanvue"],
    ["fansly", null],
    ["onlyfans", null],
  ])("%s → %j", async (platform, want) => {
    roster.list = [{ ...roster.list[0], platform }];
    renderWithProviders(<MyFeedTab />);
    await screen.findByText("a wall post");
    const add = screen.getByRole("button", { name: "New post" });
    const edit = screen.getByRole("button", { name: "Edit" });
    await waitFor(() => expect(add.getAttribute("title")).toBe(want));
    for (const b of [add, edit]) {
      expect(b.getAttribute("title")).toBe(want);
      expect(b).toHaveProperty("disabled", want !== null);
      fireEvent.click(b);
    }
    expect(screen.queryAllByRole("dialog")).toHaveLength(want ? 0 : 2);
  });

  it("while the Creator's platform loads, New post and Edit hold with the pending reason", async () => {
    rowLoading.on = true;
    renderWithProviders(<MyFeedTab />);
    await screen.findByText("a wall post");
    for (const name of ["New post", "Edit"]) {
      const b = screen.getByRole("button", { name });
      expect(b).toBeDisabled();
      expect(b).toHaveAttribute("title", CAPS_PENDING_REASON);
      fireEvent.click(b);
    }
    expect(screen.queryAllByRole("dialog")).toHaveLength(0);
  });
});

describe("My Feed — opened from a Fansly Homepage's New post", () => {
  const two = [{ id: "acc-a", nickname: "Creator A", platform: "onlyfans" }, { id: "fy-2", nickname: "Fansly B", platform: "fansly" }];

  it("lands on that Creator and opens the composer posting as them", async () => {
    roster.list = two;
    nav.search = "tab=myfeed&creator=fy-2&compose=1";
    renderWithProviders(<MyFeedTab />);
    const dialog = await screen.findByRole("dialog", { name: "New post" });
    expect(dialog.getAttribute("data-account")).toBe("fy-2");
    expect(screen.getByRole("combobox")).toHaveProperty("value", "fy-2");
  });

  it("without compose=1 it only picks the Creator; an unknown Creator falls back to the first and opens nothing", async () => {
    roster.list = two;
    nav.search = "creator=fy-2";
    renderWithProviders(<MyFeedTab />);
    await waitFor(() => expect(screen.getByRole("combobox")).toHaveProperty("value", "fy-2"));
    expect(screen.queryByRole("dialog")).toBeNull();
    cleanup();
    nav.search = "creator=gone&compose=1";
    renderWithProviders(<MyFeedTab />);
    await waitFor(() => expect(screen.getByRole("combobox")).toHaveProperty("value", "acc-a"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
