import { deleteOfListLabel, smartListsAbout, syncingText } from "@/components/growth/SmartListsTab";
import { FIELD_DEFS, fieldLabel, lifetimeSpendLabel } from "@/components/growth/smartListEditorState";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});

import SmartListsTab, { includesExpired } from "@/components/growth/SmartListsTab";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { relay, RelayError } from "@/lib/relay";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;
const del = relay.delete as unknown as Mock;

const LISTS = [
  { id: 1, account_id: "a1", name: "Whales", created_at: null, updated_at: null,
    rules: { match: "all", rules: [{ field: "lifetime_spend", op: ">=", value: 10000 }] } },
  { id: 2, account_id: "a1", name: "Active only", created_at: null, updated_at: null,
    rules: { match: "all", rules: [{ field: "status", op: "==", value: "active" }] } },
];

const RENEWAL = "platform_lacks:renewal_state";
const ONLINE = "platform_lacks:online_subscribers";

let lists: unknown[] = [];
let expiryRefusal: string | null = null;
let maxActive: number | undefined;
let client: QueryClient;
beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } });
  [get, post, del].forEach((m) => m.mockReset());
  lists = LISTS;
  expiryRefusal = null;
  maxActive = undefined;
  get.mockImplementation((path: string) => Promise.resolve(
    path.startsWith("/admin/smart-lists") ? { lists, max_active: maxActive }
      : path.startsWith("/admin/lifecycle-message-config?") ? { refusal: expiryRefusal } : {}));
  post.mockResolvedValue({ id: 3 });
  del.mockResolvedValue({});
});
afterEach(() => cleanup());

const onFanvue = () => {
  client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "a1", platform: "fanvue" }]);
  expiryRefusal = RENEWAL;
};

const mount = (accountId: string | null = "a1", creatorName?: string | null) =>
  render(<QueryClientProvider client={client}><SmartListsTab accountId={accountId} creatorName={creatorName} /></QueryClientProvider>);

const openCreateEditor = () => {
  fireEvent.click(screen.getByRole("button", { name: "Create list" }));
  const picker = screen.getByRole("dialog", { name: "Create smart list" });
  fireEvent.click(within(picker).getByRole("button", { name: /Start from scratch/ }));
  return screen.getByRole("dialog", { name: "Create smart list" });
};

describe("SmartListsTab", () => {
  it("loads an OnlyFans smart list without a lifecycle config request", async () => {
    client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "a1", platform: "onlyfans" }]);
    mount();
    await screen.findByText("Whales");
    expect(get).not.toHaveBeenCalledWith(expect.stringContaining("lifecycle-message-config"), expect.anything());
  });

  it("draws Infloww's table: List name, Criteria, Incl. expired, Fans, Actions", async () => {
    mount();
    await screen.findByText("Whales");
    const table = screen.getByRole("table", { name: "Smart lists" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(["List name", "Criteria", "Incl. expired", "Fans", "Actions"]);
    const row = (name: string) => within(screen.getByText(name).closest("tr")!).getAllByRole("cell").map((c) => c.textContent);
    expect(row("Whales")).toEqual(["Whales", "Lifetime spend (OnlyFans total) >= $100", "Includes", "-", "Sync"]);
    expect(row("Active only")[2]).toBe("Excludes");

    const includesPill = within(screen.getByText("Whales").closest("tr")!).getByText("Includes");
    expect(includesPill.className).toContain("text-ok");
    expect(includesPill.className).toContain("bg-ok/15");
    const excludesPill = within(screen.getByText("Active only").closest("tr")!).getByText("Excludes");
    expect(excludesPill.className).toContain("text-err");
    expect(excludesPill.className).toContain("bg-err/15");

    const editBtn = screen.getByRole("button", { name: "Edit Whales" });
    const deleteBtn = screen.getByRole("button", { name: "Delete Whales" });
    expect(editBtn.textContent).toBe("");
    expect(editBtn.querySelector("svg.lucide-pencil")).toBeTruthy();
    expect(deleteBtn.textContent).toBe("");
    expect(deleteBtn.querySelector("svg.lucide-trash-2")).toBeTruthy();
  });

  it("uses plain Plus on Create list, h-10 toolbar alignment, and a clearable search input", async () => {
    mount();
    await screen.findByText("Whales");
    const createBtn = screen.getByRole("button", { name: "Create list" });
    expect(createBtn.className).toContain("h-10");
    expect(createBtn.querySelector("svg.lucide-plus")).toBeTruthy();
    expect(createBtn.querySelector("circle")).toBeNull();

    expect(screen.getByRole("button", { name: "Presets" }).className).toContain("h-10");

    const searchInput = screen.getByPlaceholderText("Search list name") as HTMLInputElement;
    expect(searchInput.parentElement?.className).toContain("h-10");
    expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();

    fireEvent.change(searchInput, { target: { value: "wha" } });
    expect(screen.queryByText("Active only")).toBeNull();
    const clearBtn = screen.getByRole("button", { name: "Clear search" });
    fireEvent.click(clearBtn);
    expect(searchInput.value).toBe("");
    expect(screen.getByText("Active only")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();
  });

  it("titles the create modal with the highlighted active creator name", async () => {
    mount("a1", "Mary Chesterfield");
    await screen.findByText("Whales");
    fireEvent.click(screen.getByRole("button", { name: "Create list" }));
    const dlg = screen.getByRole("dialog", { name: "Create smart list for Mary Chesterfield" });
    const highlighted = within(dlg).getByText("Mary Chesterfield");
    expect(highlighted.tagName).toBe("SPAN");
    expect(highlighted.className).toContain("text-cta");
    fireEvent.click(within(dlg).getByRole("button", { name: "Cancel" }));

    fireEvent.click(screen.getByRole("button", { name: "Edit Whales" }));
    expect(screen.getByRole("dialog", { name: "Edit smart list" })).toBeTruthy();
  });

  it("filters by the list name search", async () => {
    mount();
    await screen.findByText("Whales");
    fireEvent.change(screen.getByPlaceholderText("Search list name"), { target: { value: "wha" } });
    expect(screen.queryByText("Active only")).toBeNull();
    expect(screen.getByText("Whales")).toBeTruthy();
    fireEvent.change(screen.getByPlaceholderText("Search list name"), { target: { value: "zzz" } });
    expect(screen.getByText("No data")).toBeTruthy();
  });

  it("says Infloww's empty text with a Create list action", async () => {
    lists = [];
    mount();
    expect(await screen.findByText("You haven’t created a smart list yet")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Create list" })).toHaveLength(2);
  });

  it("Create list opens the chooser popup, then Create smart list dialog and saves the rules", async () => {
    mount();
    await screen.findByText("Whales");
    fireEvent.click(screen.getByRole("button", { name: "Create list" }));
    const picker = screen.getByRole("dialog", { name: "Create smart list" });
    expect(within(picker).getByRole("button", { name: /Segment by total spend/ })).toBeTruthy();
    expect(within(picker).getByRole("button", { name: /New fans/ })).toBeTruthy();
    fireEvent.click(within(picker).getByRole("button", { name: /Start from scratch/ }));
    const dlg = screen.getByRole("dialog", { name: "Create smart list" });
    expect(within(dlg).getByText("Fans must meet all the conditions to be included on the list")).toBeTruthy();
    fireEvent.click(within(dlg).getByRole("button", { name: "Create smart list" }));
    expect(within(dlg).getByRole("alert").textContent).toBe("This is a required field");
    fireEvent.change(within(dlg).getByLabelText("Smart list name"), { target: { value: " Big spenders " } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Add condition" }));
    expect(within(dlg).getAllByRole("combobox", { name: "Condition" })).toHaveLength(2);
    fireEvent.click(within(dlg).getByRole("button", { name: "Create smart list" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/smart-lists", {
      account_id: "a1", name: "Big spenders",
      rules: { match: "all", rules: [
        { field: "lifetime_spend", op: ">=", value: 10000 }, { field: "lifetime_spend", op: ">=", value: 10000 }] },
    }, { cellAccountId: "a1" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("Edit opens Edit smart list with the list's name", async () => {
    mount();
    await screen.findByText("Whales");
    fireEvent.click(within(screen.getByText("Whales").closest("tr")!).getByRole("button", { name: "Edit Whales" }));
    const dlg = screen.getByRole("dialog", { name: "Edit smart list" });
    expect((within(dlg).getByLabelText("Smart list name") as HTMLInputElement).value).toBe("Whales");
  });

  it("Delete asks Delete smart list? first", async () => {
    mount();
    await screen.findByText("Whales");
    fireEvent.click(within(screen.getByText("Whales").closest("tr")!).getByRole("button", { name: "Delete Whales" }));
    const dlg = screen.getByRole("dialog", { name: "Delete smart list?" });
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(within(dlg).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("/admin/smart-lists/1", { cellAccountId: "a1" }));
  });

  it("Sync starts the OnlyFans sync; a synced row shows its members and can delete the OnlyFans list too", async () => {
    lists = [
      LISTS[0],
      { ...LISTS[1], is_active: true, of_list_id: 88, sync_state: "ok", sync_error: null,
        synced_at: "2026-10-20T10:00:00", member_count: 42 },
    ];
    mount();
    await screen.findByText("Whales");
    fireEvent.click(screen.getByRole("button", { name: "Sync Whales" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/smart-lists/1/activate", {}, { cellAccountId: "a1" }));
    const synced = within(screen.getByText("Active only").closest("tr")!).getAllByRole("cell");
    expect(synced[3].textContent).toBe("42");
    expect(within(synced[0]).getByText("synced")).toBeTruthy();
    fireEvent.click(within(screen.getByText("Active only").closest("tr")!).getByRole("button", { name: "Delete Active only" }));
    const dlg = screen.getByRole("dialog", { name: "Delete smart list?" });
    fireEvent.click(within(dlg).getByLabelText("Also delete the OnlyFans list"));
    fireEvent.click(within(dlg).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("/admin/smart-lists/2?delete_of_list=true", { cellAccountId: "a1" }));
  });

  it("a preset card pre-fills the Create smart list dialog", async () => {
    mount();
    await screen.findByText("Whales");
    fireEvent.click(screen.getByRole("button", { name: "Presets" }));
    fireEvent.click(screen.getByText("Expiring soon"));
    const dlg = screen.getByRole("dialog", { name: "Create smart list" });
    expect((within(dlg).getByLabelText("Smart list name") as HTMLInputElement).value).toBe("Expiring soon");
    expect(within(dlg).getAllByRole("combobox", { name: "Condition" }).map((s) => (s as HTMLSelectElement).value))
      .toEqual(["expires_at", "renew"]);
  });

  it("the Ghost audience preset is active fans idle 30+ days", async () => {
    mount();
    await screen.findByText("Whales");
    fireEvent.click(screen.getByRole("button", { name: "Presets" }));
    fireEvent.click(screen.getByText("Ghost audience"));
    const dlg = screen.getByRole("dialog", { name: "Create smart list" });
    expect(within(dlg).getAllByRole("combobox", { name: "Condition" }).map((s) => (s as HTMLSelectElement).value))
      .toEqual(["status", "idle_days"]);
    expect(within(dlg).getAllByRole("combobox", { name: "Operator" }).map((s) => (s as HTMLSelectElement).value))
      .toEqual(["==", "more_than"]);
  });

  it("1-click quick presets inside the chooser populate name and rules", async () => {
    mount();
    await screen.findByText("Whales");
    fireEvent.click(screen.getByRole("button", { name: "Create list" }));
    const picker = screen.getByRole("dialog", { name: "Create smart list" });
    const presets = within(picker).getByRole("group", { name: "Quick presets" });
    fireEvent.click(within(presets).getByRole("button", { name: "New sub, never chatted" }));
    const dlg = screen.getByRole("dialog", { name: "Create smart list" });
    expect((within(dlg).getByLabelText("Smart list name") as HTMLInputElement).value).toBe("New sub, never chatted");
    expect(within(dlg).getAllByRole("combobox", { name: "Condition" }).map((s) => (s as HTMLSelectElement).value))
      .toEqual(["status", "sub_start", "has_messaged_us"]);
    fireEvent.click(within(dlg).getByRole("button", { name: "Back" }));
    const picker2 = screen.getByRole("dialog", { name: "Create smart list" });
    fireEvent.click(within(within(picker2).getByRole("group", { name: "Quick presets" })).getByRole("button", { name: "Ignored 3+ PPVs" }));
    const dlg2 = screen.getByRole("dialog", { name: "Create smart list" });
    expect((within(dlg2).getByLabelText("Smart list name") as HTMLInputElement).value).toBe("Ignored 3+ PPVs");
    expect(within(dlg2).getAllByRole("combobox", { name: "Condition" }).map((s) => (s as HTMLSelectElement).value))
      .toEqual(["ignored_ppvs"]);
  });

  it("with no creator draws the frame with the creator empty state, Create list disabled", () => {
    mount(null);
    expect(screen.getByRole("columnheader", { name: "List name" })).toBeTruthy();
    expect(screen.getByText("No creator connected yet")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Create list" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("Incl. expired follows the rules and the match", () => {
    const active = { field: "status", op: "==", value: "active" } as const;
    const spend = { field: "lifetime_spend", op: ">=", value: 1 } as const;
    expect(includesExpired({ match: "all", rules: [] })).toBe(true);
    expect(includesExpired({ match: "all", rules: [spend, active] })).toBe(false);
    expect(includesExpired({ match: "any", rules: [spend, active] })).toBe(true);
    expect(includesExpired({ match: "any", rules: [active] })).toBe(false);
  });

  it.each<[string, string | null, string | null]>([
    ["Fanvue", "fanvue", "0 / 10 lists syncing to Fanvue"],
    ["Fansly", "fansly", "0 / 10 lists syncing to Fansly"],
    ["OnlyFans", "onlyfans", "0 / 10 lists syncing to OnlyFans"],
    ["an unknown platform hides the line", "myfans", null],
  ])("the sync header names the platform: %s", async (_, platform, want) => {
    client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "a1", platform }]);
    maxActive = 10;
    mount();
    await screen.findByText("Whales");
    const line = screen.queryByText(/lists syncing to/);
    expect(line?.textContent?.replace("Inflowwww extra", "").trim() ?? null).toBe(want);
  });

  describe("a refusal from the relay", () => {
    const refuse = (detail: string) => post.mockImplementation((path: string) =>
      path === "/admin/smart-lists/preview" ? Promise.reject(new RelayError(501, { detail }, detail)) : Promise.resolve({ id: 3 }));

    it.each<[string, string, boolean, string]>([
      ["renewal lack on Fanvue", RENEWAL, true, "Subscription renewal: not on Fanvue"],
      ["renewal lack, platform unknown", RENEWAL, false, "Subscription renewal: not on this platform"],
      ["not built", "not_built:subscribers_type", false, "subscribers type: not available on this platform yet"],
    ])("Preview count: %s reads as prose, the code rides in data-oi-reason", async (_n, code, fanvue, text) => {
      if (fanvue) client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "a1", platform: "fanvue" }]);
      refuse(code);
      mount();
      await screen.findByText("Whales");
      const dlg = openCreateEditor();
      fireEvent.click(within(dlg).getByRole("button", { name: "Preview count" }));
      const alert = await within(dlg).findByRole("alert");
      expect(alert.textContent).toBe(text);
      expect(alert).toHaveAttribute("data-oi-reason", code);
      expect(dlg.textContent).not.toContain(code);
    });

    it("prose from the relay shows as is, with no data-oi-reason", async () => {
      refuse("smart list rules: not on this platform");
      mount();
      await screen.findByText("Whales");
      const dlg = openCreateEditor();
      fireEvent.click(within(dlg).getByRole("button", { name: "Preview count" }));
      const alert = await within(dlg).findByRole("alert");
      expect(alert.textContent).toBe("smart list rules: not on this platform");
      expect(alert).not.toHaveAttribute("data-oi-reason");
    });
  });

  describe("renewal state held by the relay", () => {
    const openPresets = async () => {
      mount();
      await screen.findByText("Whales");
      expect(get).not.toHaveBeenCalledWith(expect.stringContaining("kind=expiry_message"), expect.anything());
      fireEvent.click(screen.getByRole("button", { name: "Presets" }));
    };
    const card = (name: string) => screen.getByText(name).closest("button")!;

    it.each<[string, string | null]>([
      ["Expiring soon", "Subscription expires: not on Fanvue"],
      ["Recently expired", "Subscription expires: not on Fanvue"],
      ["Non-spenders", null],
      ["New fans", null],
    ])("preset %s greyed: %s", async (name, reason) => {
      onFanvue();
      await openPresets();
      const el = card(name);
      await waitFor(() => expect(el.getAttribute("aria-disabled")).toBe(reason ? "true" : null));
      expect(el.getAttribute("title")).toBe(reason);
      expect(el.getAttribute("data-oi-reason")).toBe(reason ? RENEWAL : null);
    });

    it("a tap on a greyed preset shows the reason and opens no dialog", async () => {
      onFanvue();
      await openPresets();
      await waitFor(() => expect(card("Expiring soon")).toHaveAttribute("aria-disabled", "true"));
      fireEvent.click(card("Expiring soon"));
      expect(screen.getByRole("status").textContent).toBe("Subscription expires: not on Fanvue");
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("the field menu greys Last seen online, Auto-renew and Subscription expires with the reason and code", async () => {
      onFanvue();
      mount();
      await screen.findByText("Whales");
      expect(get).not.toHaveBeenCalledWith(expect.stringContaining("kind=expiry_message"), expect.anything());
      const dlg = openCreateEditor();
      const options = () => Array.from(within(dlg).getByRole("combobox", { name: "Condition" }).querySelectorAll("option"));
      await waitFor(() => expect(options().filter((o) => o.disabled).map((o) => [o.value, o.textContent, o.title, o.dataset.oiReason]))
        .toEqual([
          ["last_online_at", "Last seen online: not on Fanvue", "Last seen online: not on Fanvue", ONLINE],
          ["renew", "Auto-renew: not on Fanvue", "Auto-renew: not on Fanvue", RENEWAL],
          ["expires_at", "Subscription expires: not on Fanvue", "Subscription expires: not on Fanvue", RENEWAL],
        ]));
      expect(options().filter((o) => !o.disabled).every((o) => o.dataset.oiReason === undefined)).toBe(true);
    });

    it("Last seen online is held on Fansly and allowed on OnlyFans", async () => {
      client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "a1", platform: "fansly" }]);
      mount();
      await screen.findByText("Whales");
      const dlg = openCreateEditor();
      const opt = Array.from(within(dlg).getByRole("combobox", { name: "Condition" }).querySelectorAll("option"))
        .find((o) => o.value === "last_online_at")!;
      expect(opt.disabled).toBe(true);
      expect(opt.dataset.oiReason).toBe(ONLINE);
      cleanup();

      client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "a1", platform: "onlyfans" }]);
      mount();
      await screen.findByText("Whales");
      const ofDlg = openCreateEditor();
      const ofDisabled = Array.from(within(ofDlg).getByRole("combobox", { name: "Condition" }).querySelectorAll("option"))
        .filter((o) => o.disabled);
      expect(ofDisabled).toEqual([]);
    });

    it("an edited list that uses a held field: Preview count is greyed, a tap shows the reason and asks nothing", async () => {
      onFanvue();
      lists = [{ ...LISTS[0], id: 9, name: "Renewers", rules: { match: "all", rules: [{ field: "renew", op: "==", value: "on" }] } }];
      mount();
      await screen.findByText("Renewers");
      expect(get).not.toHaveBeenCalledWith(expect.stringContaining("kind=expiry_message"), expect.anything());
      fireEvent.click(within(screen.getByText("Renewers").closest("tr")!).getByRole("button", { name: "Edit Renewers" }));
      const dlg = screen.getByRole("dialog", { name: "Edit smart list" });
      const preview = within(dlg).getByRole("button", { name: "Preview count" });
      await waitFor(() => expect(preview).toHaveAttribute("aria-disabled", "true"));
      expect(preview).toHaveAttribute("data-oi-reason", RENEWAL);
      fireEvent.click(preview);
      const note = within(dlg).getByRole("status");
      expect(note.textContent).toBe("Auto-renew: not on Fanvue");
      expect(note.className).toContain("bottom-full");
      expect(post).not.toHaveBeenCalled();
    });

    const RENEWERS = { ...LISTS[0], id: 9, name: "Renewers", rules: { match: "all", rules: [{ field: "renew", op: "==", value: "on" }] } };

    it("a held list: Sync is greyed with the reason, Incl. expired reads -, a free list is untouched", async () => {
      onFanvue();
      lists = [RENEWERS, LISTS[1]];
      mount();
      await screen.findByText("Renewers");
      const sync = screen.getByRole("button", { name: "Sync Renewers" });
      await waitFor(() => expect(sync).toHaveAttribute("aria-disabled", "true"));
      expect(sync).toHaveAttribute("data-oi-reason", RENEWAL);
      const cells = within(screen.getByText("Renewers").closest("tr")!).getAllByRole("cell");
      expect(cells[2].textContent?.trim()).toBe("-");
      expect(cells[2]).toHaveAttribute("title", "Auto-renew: not on Fanvue");
      fireEvent.click(sync);
      expect(screen.getByRole("status").textContent).toBe("Auto-renew: not on Fanvue");
      expect(screen.getByRole("status").className).toContain("right-full");
      expect(post).not.toHaveBeenCalled();
      expect(screen.getByRole("button", { name: "Sync Active only" })).not.toHaveAttribute("aria-disabled");
      expect(within(screen.getByText("Active only").closest("tr")!).getAllByRole("cell")[2].textContent).toBe("Excludes");
    });

    it("a held list already syncing can still be stopped", async () => {
      onFanvue();
      lists = [{ ...RENEWERS, is_active: true, of_list_id: 5, sync_state: "ok", sync_error: null, synced_at: null, member_count: 3 }];
      mount();
      await screen.findByText("Renewers");
      await waitFor(() => expect(within(screen.getByText("Renewers").closest("tr")!).getAllByRole("cell")[2].textContent?.trim()).toBe("-"));
      const stop = screen.getByRole("button", { name: "Stop syncing Renewers" });
      expect(stop).not.toHaveAttribute("aria-disabled");
      fireEvent.click(stop);
      await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/smart-lists/9/deactivate", {}, { cellAccountId: "a1" }));
    });

    it("not held: Expiring soon opens and Preview count is live", async () => {
      post.mockResolvedValue({ count: 1, total_fans: 2, sample: [] });
      await openPresets();
      fireEvent.click(card("Expiring soon"));
      const dlg = screen.getByRole("dialog", { name: "Create smart list" });
      const preview = within(dlg).getByRole("button", { name: "Preview count" });
      expect(preview).not.toHaveAttribute("aria-disabled");
      fireEvent.click(preview);
      await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/smart-lists/preview", expect.anything(), expect.anything()));
    });
  });
});

describe("Smart lists copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["about", smartListsAbout, "onlyfans", "Saved dynamic fan lists: build the criteria once (spend / recency / subscription / tag) and reuse the list as a mass-message audience, or sync it to an OnlyFans list. Preview the exact count before you save."],
    ["about", smartListsAbout, "privacy", "Saved dynamic fan lists: build the criteria once (spend / recency / subscription / tag) and reuse the list as a mass-message audience, or sync it to a privacy.com.br list. Preview the exact count before you save."],
    ["delete tick", deleteOfListLabel, "onlyfans", "Also delete the OnlyFans list"],
    ["delete tick", deleteOfListLabel, "privacy", "Also delete the privacy.com.br list"],
    ["syncing", (p) => syncingText(2, 5, p), "onlyfans", "2 / 5 lists syncing to OnlyFans"],
    ["syncing", (p) => syncingText(2, 5, p), "privacy", "2 / 5 lists syncing to privacy.com.br"],
    ["lifetime spend", lifetimeSpendLabel, "onlyfans", "Lifetime spend (OnlyFans total)"],
    ["lifetime spend", lifetimeSpendLabel, "privacy", "Lifetime spend (privacy.com.br total)"],
    ["field label", (p) => fieldLabel(FIELD_DEFS.find((f) => f.field === "lifetime_spend")!, p), "onlyfans", "Lifetime spend (OnlyFans total)"],
    ["field label", (p) => fieldLabel(FIELD_DEFS.find((f) => f.field === "lifetime_spend")!, p), "privacy", "Lifetime spend (privacy.com.br total)"],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
