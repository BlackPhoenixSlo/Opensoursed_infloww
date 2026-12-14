import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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
vi.mock("@/components/chat/VaultPicker", () => ({ VaultPicker: () => null }));
const roster = vi.hoisted(() => ({ list: [] as Array<{ id: string; nickname: string; has_session: boolean }> }));
vi.mock("@/hooks/useAccounts", () => ({
  usePlatformAccounts: () => roster.list,
  useActiveAccounts: () => roster.list,
  ownerAccountsQuery: (u?: string) => ({ queryKey: ["accounts", u ?? "anon"], queryFn: async () => ({ accounts: [] }) }),
}));

import { NOT_WIRED } from "@/components/growth/ScriptsParts";
import {
  ROSTER, TAGGED, box, expectInOrder, mountList, mountLive, mountTagged, rows, scriptsPageHooks, sidebar,
} from "@/components/growth/scriptsPageTestHarness";

scriptsPageHooks(() => {
  roster.list = ROSTER;
});

const titles = () => rows().map((r) => within(r).getByRole("checkbox").getAttribute("aria-label")!.replace(/^Select /, ""));
const trigger = () => screen.getByRole("button", { name: /^Sort: / });
const sortMenu = () => {
  if (trigger().getAttribute("aria-expanded") !== "true") fireEvent.click(trigger());
  return screen.getByRole("menu", { name: "Sort" });
};
const menuShape = () => [...sortMenu().querySelectorAll("[role='menuitemradio'], [role='menuitem'], [role='separator']")]
  .map((el) => {
    const role = el.getAttribute("role");
    if (role === "separator") return "—";
    const flags = [el.getAttribute("aria-checked") === "true" && "checked", (el as HTMLButtonElement).disabled && "disabled"];
    return [el.textContent, ...flags.filter(Boolean)].join(":");
  });
const sortBy = (item: string) => fireEvent.click(within(sortMenu()).getByRole("menuitemradio", { name: item }));
const entries = (side: string, list: string) =>
  within(within(sidebar(side)).getByRole("list", { name: list })).getAllByRole("listitem").map((li) => li.textContent);
const searchBox = () => screen.getByRole("searchbox", { name: "Search script names and text" });
const search = (q: string) => fireEvent.change(searchBox(), { target: { value: q } });
const field = (name: string) => fireEvent.click(within(screen.getByRole("tablist", { name: "Search in" })).getByRole("tab", { name }));
const openSearch = () => fireEvent.click(screen.getByRole("button", { name: "Search" }));
const back = () => fireEvent.click(screen.getByRole("button", { name: "Back" }));
const bar = () => screen.queryByRole("toolbar", { name: "Selection" });

describe("the Sort popover", () => {
  it("on the Tag tab: Recent / Name / Custom (not wired), Ascending / Descending, Customize order not wired; Name ascending", async () => {
    await mountLive([{ ...TAGGED[1], id: 6, title: "late", tags: ["VIP"], updated_at: "2026-11-01T00:00:00" }]);
    const side = sidebar("Tags");
    expectInOrder([within(side).getByRole("button", { name: "Sort: Name" }), within(side).getByRole("button", { name: "Search tags" })]);
    expect(menuShape()).toEqual([
      "Recent", "Name:checked", "Custom:disabled", "—", "Ascending:checked", "Descending", "—", "Customize order:disabled",
    ]);
    expect(within(sortMenu()).getByRole("menuitemradio", { name: "Custom" })).toHaveAttribute("title", NOT_WIRED);
    expect(within(sortMenu()).getByRole("menuitem", { name: "Customize order" })).toHaveAttribute("title", NOT_WIRED);
    const tags = (...names: string[]) => ["All scripts6 scripts", ...names.map((n) => `${n}2 scripts`), "Uncategorized3 scripts"].map((t) => `${t}·—·—`);
    expect(entries("Tags", "Tag list")).toEqual(tags("Opener", "VIP"));
    sortBy("Descending");
    expect(screen.queryByRole("menu", { name: "Sort" })).toBeNull();
    expect(entries("Tags", "Tag list")).toEqual(tags("VIP", "Opener"));
    sortBy("Ascending");
    sortBy("Recent");
    expect(trigger()).toHaveAccessibleName("Sort: Recent");
    expect(entries("Tags", "Tag list")).toEqual(tags("Opener", "VIP"));
    sortBy("Descending");
    expect(entries("Tags", "Tag list")).toEqual(tags("VIP", "Opener"));
  });

  it("on the Sequence tab: Custom picked by default and pickable; Customize order not wired", async () => {
    await mountTagged();
    fireEvent.click(screen.getByRole("tab", { name: "Sequence" }));
    expect(within(sidebar("Sequences")).getByRole("button", { name: "Sort: Custom" })).toBeInTheDocument();
    expect(menuShape()).toEqual([
      "Recent", "Name", "Custom:checked", "—", "Ascending:checked", "Descending", "—", "Customize order:disabled",
    ]);
  });

  it("opens from the keyboard on the checked choice, arrows skip disabled ones, Enter picks, Escape only while open", async () => {
    const user = userEvent.setup();
    await mountTagged();
    const focused = () => document.activeElement?.textContent;
    trigger().focus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("menu", { name: "Sort" })).toBeInTheDocument();
    expect(focused()).toBe("Name");
    await user.keyboard("{ArrowDown}");
    expect(focused()).toBe("Ascending");
    await user.keyboard("{ArrowUp}{ArrowUp}");
    expect(focused()).toBe("Recent");
    await user.keyboard("{ArrowUp}");
    expect(focused()).toBe("Descending");
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("menu", { name: "Sort" })).toBeNull();
    expect(trigger()).toHaveFocus();
    expect(entries("Tags", "Tag list")).toEqual(["All scripts5 scripts·—·—", "VIP1 script·—·—", "Opener2 scripts·—·—", "Uncategorized3 scripts·—·—"]);
    await user.keyboard(" ");
    expect(focused()).toBe("Name");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu", { name: "Sort" })).toBeNull();
    expect(trigger()).toHaveFocus();
    expect(fireEvent.keyDown(trigger(), { key: "Escape" })).toBe(true);
  });

  it("closes when focus leaves the panel", async () => {
    const user = userEvent.setup();
    await mountTagged();
    trigger().focus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("menu", { name: "Sort" })).toBeInTheDocument();
    act(() => within(sidebar("Tags")).getByRole("button", { name: "Search tags" }).focus());
    expect(screen.queryByRole("menu", { name: "Sort" })).toBeNull();
  });

  it("stays open on a blur with no next focus target, so a later pick still applies", async () => {
    const user = userEvent.setup();
    await mountTagged();
    trigger().focus();
    await user.keyboard("{Enter}");
    const menu = screen.getByRole("menu", { name: "Sort" });
    const items = within(menu).getAllByRole("menuitemradio");
    const other = items.find((i) => i.getAttribute("aria-checked") !== "true")!;
    const label = other.textContent!.trim();
    fireEvent.blur(items[0], { relatedTarget: null });
    expect(screen.getByRole("menu", { name: "Sort" })).toBeInTheDocument();
    await user.click(other);
    expect(trigger()).toHaveTextContent(label);
  });

  it("keeps Uncategorized in the desktop Entry list past the 200-row cap", async () => {
    const list = Array.from({ length: 201 }, (_, i) => ({
      id: i + 1, account_id: "acc-a", title: `s${i + 1}`, text: `body ${i + 1}`, price: 0, locked_text: false, media: [],
      tags: [`tag ${String(i + 1).padStart(3, "0")}`],
    }));
    await mountList([...list, { ...list[0], id: 500, title: "loose", text: "no tag", tags: [] }], "body 1");
    const shown = entries("Tags", "Tag list");
    expect(shown).toHaveLength(202);
    expect(shown[0]).toBe("All scripts202 scripts·—·—");
    expect(shown.at(-1)).toBe("Uncategorized1 script·—·—");
    expect(within(sidebar("Tags")).getByRole("button", { name: "Show more (1)" })).toBeInTheDocument();
  });

  it("on a phone the Entry list is the native select plus the sort trigger", async () => {
    await mountTagged();
    const side = sidebar("Tags");
    expectInOrder([within(side).getByRole("combobox", { name: "Pick tag" }), within(side).getByRole("button", { name: "Sort: Name" })]);
  });

  it("the Entry list's search icon swaps to an input that filters the tags, fixed rows kept", async () => {
    await mountTagged();
    const side = sidebar("Tags");
    expect(within(side).queryByRole("searchbox")).toBeNull();
    fireEvent.click(within(side).getByRole("button", { name: "Search tags" }));
    fireEvent.change(within(side).getByRole("searchbox", { name: "Search tags" }), { target: { value: "op" } });
    expect(entries("Tags", "Tag list")).toEqual(["All scripts5 scripts·—·—", "Opener2 scripts·—·—", "Uncategorized3 scripts·—·—"]);
    expect(titles()).toHaveLength(5);
    fireEvent.keyDown(within(side).getByRole("searchbox", { name: "Search tags" }), { key: "Escape" });
    expect(within(side).getByRole("button", { name: "Search tags" })).toBeInTheDocument();
    expect(entries("Tags", "Tag list")).toHaveLength(4);
  });

  it("in Manage scripts: Recent / Name, Descending, Customize order not wired; no selects", async () => {
    await mountTagged();
    fireEvent.click(screen.getByRole("button", { name: "Manage scripts" }));
    expect(trigger()).toHaveAccessibleName("Sort: Recent");
    expect(menuShape()).toEqual(["Recent:checked", "Name", "—", "Ascending", "Descending:checked", "—", "Customize order:disabled"]);
    expect(screen.queryByRole("combobox", { name: "Sort by" })).toBeNull();
  });
});

describe("the Search view", () => {
  it("shows back, the input and the field tabs; nothing until typing; hides the Entry list", async () => {
    await mountTagged();
    openSearch();
    expectInOrder([screen.getByRole("button", { name: "Back" }), searchBox()]);
    expect(searchBox()).toHaveAttribute("placeholder", "Search script names and text");
    expect(searchBox()).toHaveFocus();
    const tabs = within(screen.getByRole("tablist", { name: "Search in" })).getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["All", "Script name", "Script text", "Sequence", "Tag"]);
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByRole("complementary", { name: /^(Tags|Sequences)$/ })).toBeNull();
    expect(screen.queryByRole("tablist", { name: "Scripts" })).toBeNull();
    expect(screen.queryByRole("list", { name: "Scripts list" })).toBeNull();
    expect(screen.queryByText("No data")).toBeNull();
    expect(screen.queryByRole("button", { name: "Manage scripts" })).toBeNull();
  });

  it.each<[string, string, string, string[]]>([
    ["All matches Script notes", "All", "9pm", ["Greeting"]],
    ["All matches the Sequence name", "All", "new sub", ["ask location", "answer job", "ask fantasy"]],
    ["Script name matches titles", "Script name", "ask", ["ask location", "ask fantasy"]],
    ["Script text matches the text", "Script text", "waitress", ["answer job"]],
    ["Sequence matches the Sequence name", "Sequence", "sub", ["ask location", "answer job", "ask fantasy"]],
    ["Tag matches any tag", "Tag", "vip", ["Greeting"]],
  ])("%s", async (_n, tab, q, want) => {
    await mountTagged();
    openSearch();
    field(tab);
    search(q);
    expect(titles()).toEqual(want);
  });

  it("reads No data when nothing matches", async () => {
    await mountTagged();
    openSearch();
    search("9pm");
    expect(titles()).toEqual(["Greeting"]);
    field("Script name");
    expect(within(screen.getByRole("list", { name: "Scripts list" })).queryAllByRole("listitem")).toHaveLength(0);
    expect(screen.getByText("No data")).toBeInTheDocument();
  });

  it.each<[string, () => void, string]>([
    ["the Tag tab", () => {}, "Tag"],
    ["the Sequence tab", () => fireEvent.click(screen.getByRole("tab", { name: "Sequence" })), "Sequence"],
  ])("back returns to %s with the search and selection cleared; that view no longer filters", async (_n, go, tab) => {
    await mountTagged();
    go();
    const before = titles();
    openSearch();
    search("greeting");
    fireEvent.click(box("Greeting"));
    expect(bar()).not.toBeNull();
    back();
    expect(screen.getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
    expect(bar()).toBeNull();
    expect(titles()).toEqual(before);
    expect(screen.queryByRole("searchbox")).toBeNull();
    openSearch();
    expect(searchBox()).toHaveValue("");
    expect(screen.queryByRole("list", { name: "Scripts list" })).toBeNull();
  });

  it("opens from Manage scripts and back returns there", async () => {
    await mountTagged();
    fireEvent.click(screen.getByRole("button", { name: "Manage scripts" }));
    openSearch();
    search("ask");
    expect(titles()).toEqual(["ask location", "ask fantasy"]);
    back();
    expect(screen.getByRole("heading", { name: "Manage scripts" })).toBeInTheDocument();
    expect(titles()).toHaveLength(5);
  });

  it("a Creator switch returns to the view the search came from, the search cleared", async () => {
    await mountTagged();
    fireEvent.click(screen.getByRole("tab", { name: "Sequence" }));
    openSearch();
    search("ask");
    fireEvent.click(screen.getByRole("combobox", { name: "Creator" }));
    fireEvent.click(within(screen.getByRole("listbox", { name: "Creator" })).getByRole("option", { name: /Creator B/ }));
    expect(screen.queryByRole("searchbox", { name: "Search script names and text" })).toBeNull();
    expect(screen.getByRole("tab", { name: "Sequence" })).toHaveAttribute("aria-selected", "true");
    openSearch();
    expect(searchBox()).toHaveValue("");
  });
});
