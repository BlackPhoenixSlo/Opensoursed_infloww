import { describe, expect, it, vi, beforeEach } from "vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ({ user: { user_id: "owner-A" }, loading: false }),
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay, get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn(), uploadFile: vi.fn(),
    },
  };
});
vi.mock("@/hooks/useVaultMedia", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useVaultMedia")>()),
  useChatterFolderAccess: () => ({ isLoading: false, isError: false, data: undefined }),
}));
const renderCap = vi.hoisted(() => ({ step: undefined as number | undefined }));
vi.mock("@/hooks/useRenderCap", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/hooks/useRenderCap")>();
  return { useRenderCap: (total: number, key: string, step?: number) => mod.useRenderCap(total, key, renderCap.step ?? step) };
});
vi.mock("@/components/chat/VaultPicker", () => ({ VaultPicker: () => null }));
const roster = vi.hoisted(() => ({ list: [] as Array<{ id: string; nickname: string; has_session: boolean }> }));
vi.mock("@/hooks/useAccounts", () => ({
  usePlatformAccounts: () => roster.list,
  useActiveAccounts: () => roster.list,
  ownerAccountsQuery: (u?: string) => ({ queryKey: ["accounts", u ?? "anon"], queryFn: async () => ({ accounts: [] }) }),
}));

import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import {
  RELABEL, ROSTER, TAGGED, box, del, expectInOrder, mountList, mountLive, mountTagged, nameBox, post, rowItem, rowMenuOpen, rows,
  scriptsPageHooks, sidebar,
} from "@/components/growth/scriptsPageTestHarness";

scriptsPageHooks(() => {
  roster.list = ROSTER;
});

const searchFor = (q: string) => () => {
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  fireEvent.change(screen.getByRole("searchbox", { name: "Search script names and text" }), { target: { value: q } });
};

describe("row menus, card selection and the Selection bar", () => {
  const menuItems = (row: HTMLElement) => within(rowMenuOpen(row)).getAllByRole("menuitem").map((m) => m.textContent);
  const bar = () => screen.getByRole("toolbar", { name: "Selection" });
  const barItems = () => within(bar()).getAllByRole("button").map((b) => b.textContent?.trim() || b.getAttribute("aria-label"));
  let asked: string[];
  beforeEach(() => {
    asked = [];
    vi.stubGlobal("confirm", (m: string) => { asked.push(m); return true; });
  });

  it.each<[string, string[], () => void]>([
    ["All scripts", ["Edit", "Delete script"], () => {}],
    ["Uncategorized", ["Edit", "Delete script"], () => fireEvent.click(within(sidebar("Tags")).getByText("Uncategorized"))],
    ["a named Tag", ["Edit", "Remove from tag", "Delete script"], () => fireEvent.click(within(sidebar("Tags")).getByText("VIP"))],
    ["a Sequence", ["Edit", "Remove from sequence", "Delete script"],
      () => fireEvent.click(screen.getByRole("tab", { name: "Sequence" }))],
    ["Manage scripts", ["Edit", "Delete script"], () => fireEvent.click(screen.getByRole("button", { name: "Manage scripts" }))],
    ["the Search view", ["Edit", "Delete script"], searchFor("ask")],
  ])("the row menu in %s offers %j, Delete script in red", async (_n, want, go) => {
    await mountTagged();
    go();
    expect(menuItems(rows()[0])).toEqual(want);
    expect(rowItem(rows()[0], "Delete script")).toHaveClass("text-err");
  });

  it("keeps today's confirmations for delete, remove from tag and remove from sequence", async () => {
    await mountTagged();
    fireEvent.click(rowItem(rows()[0], "Delete script"));
    await waitFor(() => expect(del).toHaveBeenCalledWith("/admin/saved-replies/1", { cellAccountId: "acc-a" }));
    fireEvent.click(within(sidebar("Tags")).getByText("VIP"));
    fireEvent.click(rowItem(rows()[0], "Remove from tag"));
    fireEvent.click(screen.getByRole("tab", { name: "Sequence" }));
    fireEvent.click(rowItem(rows()[0], "Remove from sequence"));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    expect(asked).toEqual([
      "Delete script?\n\nThis script will also be deleted from sequences that utilized this script.",
      "Remove this script?\n\nThe script will be removed from this tag.",
      "Remove this script?\n\nRemove this script from this sequence. You can add the script back any time you want.",
    ]);
  });

  it("double-click on a card opens Edit on that Script", async () => {
    await mountTagged();
    fireEvent.doubleClick(within(rows()[1]).getByText("Unlock this one"));
    expect(screen.getByRole("dialog", { name: "Edit script" })).toBeInTheDocument();
    expect(nameBox()).toHaveValue("Unlock");
  });

  it("a click on a card's empty area toggles its selection; controls, selected text and a double-click do not", async () => {
    await mountTagged();
    const text = () => within(rows()[0]).getByText("Hey there");
    const settle = () => act(() => { vi.advanceTimersByTime(300); });
    vi.useFakeTimers();
    try {
      fireEvent.click(text());
      expect(box("Greeting")).not.toBeChecked();
      settle();
      expect(box("Greeting")).toBeChecked();
      fireEvent.click(text());
      settle();
      expect(box("Greeting")).not.toBeChecked();
      fireEvent.click(within(rows()[1]).getByRole("button", { name: "Share script" }));
      fireEvent.click(within(screen.getByRole("dialog", { name: "Share script with other Creators" }))
        .getByRole("button", { name: "Cancel" }));
      vi.spyOn(window, "getSelection").mockReturnValueOnce({ toString: () => "Hey" } as Selection);
      fireEvent.click(text());
      fireEvent.click(text(), { detail: 1 });
      fireEvent.click(text(), { detail: 2 });
      fireEvent.doubleClick(text());
      settle();
    } finally {
      vi.useRealTimers();
    }
    await screen.findByRole("dialog", { name: "Edit script" });
    expect(box("Greeting")).not.toBeChecked();
    expect(box("Unlock")).not.toBeChecked();
  });

  it.each<[string, string, () => void]>([
    ["All scripts", "Delete", () => {}],
    ["a named Tag", "Remove from tag", () => fireEvent.click(within(sidebar("Tags")).getByText("Opener"))],
    ["a Sequence", "Remove from sequence", () => fireEvent.click(screen.getByRole("tab", { name: "Sequence" }))],
    ["Manage scripts", "Delete", () => fireEvent.click(screen.getByRole("button", { name: "Manage scripts" }))],
  ])("in %s the Selection bar sits after the list, sticky at the bottom, with Share, Add to tag and %s", async (_n, last, go) => {
    await mountTagged();
    go();
    fireEvent.click(within(rows()[0]).getByRole("checkbox"));
    expect(bar()).toHaveTextContent(/^Selected1/);
    expect(bar()).toHaveClass("sticky", "bottom-[env(safe-area-inset-bottom)]");
    expectInOrder([screen.getByRole("list", { name: "Scripts list" }), bar()]);
    expect(barItems()).toEqual(["Clear selection", "Share", "Add to tag", last]);
  });

  it("the bar's Share gets exactly the checked Scripts, Select all including those behind Show more", async () => {
    post.mockResolvedValue({ copied: 1, skipped: 0, media_dropped: 0 });
    renderCap.step = 2;
    try {
      await mountTagged();
      const share = () => {
        fireEvent.click(within(bar()).getByRole("button", { name: "Share" }));
        const dialog = screen.getByRole("dialog", { name: "Share script with other Creators" });
        fireEvent.click(within(dialog).getByRole("checkbox", { name: "Creator B" }));
        fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
      };
      fireEvent.click(box("Unlock"));
      fireEvent.click(box("Greeting"));
      fireEvent.click(box("Unlock"));
      fireEvent.click(box("Unlock"));
      share();
      await waitFor(() => expect(post).toHaveBeenLastCalledWith("/admin/saved-replies/copy", expect.objectContaining({ ids: [1, 2] })));
      fireEvent.click(within(screen.getByRole("dialog", { name: "Shared" })).getAllByRole("button", { name: "Close" })[0]);
      expect(rows()).toHaveLength(3);
      fireEvent.click(screen.getByRole("checkbox", { name: "Select all" }));
      expect(bar()).toHaveTextContent(/^Selected5/);
      share();
      await waitFor(() => expect(post).toHaveBeenLastCalledWith("/admin/saved-replies/copy", expect.objectContaining({ ids: [1, 2, 3, 4, 5] })));
    } finally {
      renderCap.step = undefined;
    }
  });

  it("Select all on an 1,800-script library deletes all 1,800 in one batch POST, past the render cap", async () => {
    const ids = Array.from({ length: 1800 }, (_, i) => i + 1);
    await mountList(ids.map((id) => ({
      id, account_id: "acc-a", title: `s${id}`, text: `body ${id}`, price: 0, locked_text: false, media: [],
    })), "body 1");
    expect(rows().length).toBeLessThan(1800);
    fireEvent.click(screen.getByRole("checkbox", { name: "Select all" }));
    expect(bar()).toHaveTextContent(/^Selected1800/);
    fireEvent.click(within(bar()).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(asked).toEqual(["Delete 1800 scripts?\n\nThis script will also be deleted from sequences that utilized this script."]);
    expect(post.mock.calls[0][0]).toBe("/admin/saved-replies/delete?account_id=acc-a");
    expect([...post.mock.calls[0][1].ids].sort((a, b) => a - b)).toEqual(ids);
    expect(del).not.toHaveBeenCalled();
  });

  it("the toolbar holds Select all, then Expand scripts", async () => {
    await mountTagged();
    const all = screen.getByRole("checkbox", { name: "Select all" });
    const expand = screen.getByRole("switch", { name: "Expand scripts" });
    expectInOrder([all, expand]);
  });

  it.each<[string, () => void, number]>([
    ["Clear selection", () => fireEvent.click(within(bar()).getByRole("button", { name: "Clear selection" })), 0],
    ["Select all", () => fireEvent.click(screen.getByRole("checkbox", { name: "Select all" })), 5],
    ["A tag switch", () => fireEvent.click(within(sidebar("Tags")).getByText("Opener")), 0],
  ])("%s voids a card click still waiting out the double-click window", async (_n, press, want) => {
    await mountTagged();
    fireEvent.click(box("Unlock"));
    vi.useFakeTimers();
    try {
      fireEvent.click(within(rows()[0]).getByText("Hey there"), { detail: 1 });
      press();
      act(() => { vi.advanceTimersByTime(300); });
      expect(rows().filter((r) => within(r).getByRole<HTMLInputElement>("checkbox").checked)).toHaveLength(want);
    } finally {
      vi.useRealTimers();
    }
  });

  it("draws the chips column (Sequence first, 3 Tags, +N) in the Tag, Manage and Search views only", async () => {
    await mountLive([{ ...TAGGED[3], id: 6, title: "many", tags: ["t1", "t2", "t3", "t4", "t5"], script_id: "Alpha" }]);
    const chipsOf = (title: string) => {
      const row = rows().find((r) => within(r).queryByText(title))!;
      return within(row).getByLabelText("Tags");
    };
    expect([...chipsOf("many").querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Alpha", "t1", "t2", "t3", "+2"]);
    fireEvent.click(screen.getByRole("button", { name: "Manage scripts" }));
    expect(chipsOf("many")).toBeInTheDocument();
    searchFor("many")();
    expect([...chipsOf("many").querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Alpha", "t1", "t2", "t3", "+2"]);
    fireEvent.click(within(chipsOf("many")).getByTitle("Sequence: Alpha"));
    expect(screen.getByRole("tab", { name: "Sequence" })).toHaveAttribute("aria-selected", "true");
    expect(within(sidebar("Sequences")).getByRole("button", { name: /Alpha/, current: true })).toBeInTheDocument();
    for (const row of rows()) expect(within(row).queryByLabelText("Tags")).toBeNull();
  });

  it("the Sequence header card: name, Fill and Add step as extras, a menu of Share / Rename / Delete; no Created by when unknown", async () => {
    await mountLive();
    fireEvent.click(screen.getByRole("tab", { name: "Sequence" }));
    const head = screen.getByRole("heading", { name: "New Sub" }).closest("section")!;
    expect(within(head).getByRole("button", { name: "Fill with content" }).parentElement).toHaveAttribute("title", EXTRA_LABEL);
    expect(within(head).getByRole("button", { name: "Fill with content" })).toHaveClass("text-accent-fg");
    expect(within(head).getByRole("button", { name: "Add step" })).toHaveAttribute("title", EXTRA_LABEL);
    expect(within(head).getByRole("button", { name: "Add step" })).toHaveClass("text-accent-fg");
    expect(head).toHaveTextContent(/Created on: /);
    expect(head).toHaveTextContent(/Last modified on: /);
    expect(head).not.toHaveTextContent(/：/);
    expect(head).not.toHaveTextContent(/Created by/);
    const open = () => {
      fireEvent.click(within(head).getByRole("button", { name: "Sequence actions" }));
      return screen.getByRole("menu", { name: "Sequence actions" });
    };
    expect(within(open()).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Share", "Rename", "Delete"]);
    fireEvent.click(within(screen.getByRole("menu", { name: "Sequence actions" })).getByRole("menuitem", { name: "Share" }));
    const share = screen.getByRole("dialog", { name: "Share script with other Creators" });
    fireEvent.click(within(share).getByRole("checkbox", { name: "Creator B" }));
    fireEvent.click(within(share).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/saved-replies/copy", expect.objectContaining({ ids: [3, 4, 5] })));
    fireEvent.click(within(open()).getByRole("menuitem", { name: "Rename" }));
    expect(screen.getByRole("dialog", { name: "Modify sequence name" })).toBeInTheDocument();
    fireEvent.click(within(screen.getByRole("dialog", { name: "Modify sequence name" })).getByRole("button", { name: "Cancel" }));
    fireEvent.click(within(open()).getByRole("menuitem", { name: "Delete" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(RELABEL, { kind: "sequence", from: "New Sub" }));
    expect(asked).toEqual(["Delete the Sequence?\n\nAre you sure you want to delete this sequence? Its scripts stay in the library."]);
    expect(del).not.toHaveBeenCalled();
  });

  it("lets script titles use full width on phones instead of clamping to 118px", async () => {
    await mountLive();
    const title = rows()[0].querySelector(".line-clamp-3")!.closest("div.shrink-0")!;
    expect(title).toHaveClass("sm:w-[118px]");
    expect(title).not.toHaveClass("w-[118px]");
  });
});
