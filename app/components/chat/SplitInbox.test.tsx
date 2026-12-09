import { useState } from "react";
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { RelayError } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { SplitInbox } from "./SplitInbox";

const relayMock = vi.hoisted(() => ({ get: vi.fn(), patch: vi.fn(), put: vi.fn() }));
const mapMock = vi.hoisted(() => ({ loadCellMap: vi.fn() }));
vi.mock("@/lib/cellMap", async (orig) => ({
  ...(await orig<typeof import("@/lib/cellMap")>()),
  loadCellMap: mapMock.loadCellMap,
}));
import { resetCellFlagForTests } from "@/lib/cellFlag";
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: relayMock,
}));

const rosterMock = vi.hoisted(() => ({ rows: [] as unknown[] }));
vi.mock("@/hooks/useRoster", () => ({ useRoster: () => ({ rows: rosterMock.rows }) }));
vi.mock("@/hooks/useAccounts", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useAccounts")>()),
  useUngroupedPlatformAccounts: () => [
    { id: "100000001", nickname: "Fixture Creator One" },
    { id: "100000009", nickname: "Fixture Creator Nine" },
  ],
}));

const ACCOUNT_ID = "100000001";
const ROSTER = [
  { chatter_id: "c-a", display_name: "Fixture Chatter A", is_active: true, kind: "login", account_ids: null },
  { chatter_id: "c-b", display_name: "Fixture Chatter B", is_active: true, kind: "login", account_ids: [ACCOUNT_ID] },
  { chatter_id: "c-x", display_name: "Fixture Chatter X", is_active: true, kind: "login", account_ids: ["100000009"] },
];
const STORED = { group_count: 3, assignments: { "200000001": 2 } };
const FANS = [
  { id: 200000001, name: "Fixture Fan One", accountId: ACCOUNT_ID },
  { id: 200000002, name: "Fixture Fan Two", accountId: ACCOUNT_ID },
  { id: 200000003, name: "Fixture Fan Three", accountId: ACCOUNT_ID },
];
let stored: { group_count: number; assignments: Record<string, number>; chatter_groups?: Record<string, number> } = STORED;

function Host() {
  const [open, setOpen] = useState(true);
  return <SplitInbox scope="model" accountIds={[ACCOUNT_ID]} open={open} onClose={() => setOpen(false)} fans={FANS} />;
}

const dialog = () => screen.queryByRole("dialog", { name: "Split Inbox settings" });
const countSelect = async () =>
  within((await screen.findByRole("dialog", { name: "Split Inbox settings" })))
    .findByRole("combobox", { name: "Choose the number of groups" });

const fansRegion = () => screen.getByRole("region", { name: "Reassign fans to different groups" });
const fanRow = (name: string) => within(fansRegion()).getByRole("group", { name });
const fanGroups = (name: string) => within(fanRow(name)).getAllByRole("button").map((b) => b.textContent);
const fanPicked = (name: string) =>
  within(fanRow(name)).getAllByRole("button").find((b) => b.getAttribute("aria-pressed") === "true")?.textContent;
const fanMoved = (name: string) => within(fanRow(name).closest("li")!).queryByRole("img", { name: "moved" }) !== null;
const fansListed = () => within(fansRegion()).getAllByRole("group").map((g) => g.getAttribute("aria-label"));
const tapFan = (user: ReturnType<typeof userEvent.setup>, name: string, group: number) =>
  user.click(within(fanRow(name)).getByRole("button", { name: String(group) }));
const locksRegion = () => screen.queryByRole("region", { name: "Locked chatters" });

beforeEach(() => {
  stored = STORED;
  rosterMock.rows = [];
  relayMock.get.mockImplementation((path: string) =>
    path.startsWith(`/admin/split-inbox?account_id=${ACCOUNT_ID}`)
      ? Promise.resolve({ account_id: ACCOUNT_ID, config: stored })
      : Promise.reject(new Error(`unrouted GET ${path}`)));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("SplitInbox", () => {
  it("All Models with one Creator saves the default and hides per-fan moves", async () => {
    const user = userEvent.setup();
    relayMock.patch.mockResolvedValue({ configs: {} });
    renderWithProviders(<SplitInbox scope="all" accountIds={[ACCOUNT_ID]} open onClose={() => {}} fans={FANS} />);
    await user.selectOptions(await countSelect(), "2");
    expect(screen.getByText("Applies to this model and new ones")).toBeVisible();
    expect(screen.queryByRole("region", { name: "Reassign fans to different groups" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(relayMock.patch).toHaveBeenCalledWith("/admin/split-inbox", {
      account_ids: [ACCOUNT_ID], group_count: 2, as_default: true,
    });
  });

  it.each([
    ["not_owner", "Could not save for Fixture Creator Nine", "Default settings were skipped"],
    ["split_inbox_stale_group", "Could not save for Fixture Creator Nine", "Default settings were skipped"],
    ["default", "Could not save default settings", "HTTP 403"],
  ])("keeps committed Creator writes visible when %s fails", async (error, failure, defaultOutcome) => {
    const user = userEvent.setup();
    const other = "100000009";
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.append(meta);
    resetCellFlagForTests();
    try {
      mapMock.loadCellMap.mockResolvedValue({
        accounts: [{ account_id: ACCOUNT_ID, cell: "s02" }, { account_id: other, cell: "s03" }],
      });
      relayMock.get.mockResolvedValue({ config: STORED });
      relayMock.patch.mockImplementation((_path, { account_ids: [id] }) => {
        if (error !== "default" && id === other) {
          return Promise.reject(new RelayError(409, { detail: { error } }, "Fixture request refused"));
        }
        return Promise.resolve({ configs: { [id]: STORED } });
      });
      relayMock.put.mockRejectedValue(new RelayError(403, null));
      renderWithProviders(<SplitInbox scope="all" accountIds={[ACCOUNT_ID, other]} open onClose={() => {}} fans={FANS} />);
      await user.selectOptions(await countSelect(), "2");
      await user.click(screen.getByRole("button", { name: "Save" }));
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("Saved for Fixture Creator One");
      expect(alert).toHaveTextContent(failure);
      expect(alert).toHaveTextContent(defaultOutcome);
      expect(relayMock.put).toHaveBeenCalledTimes(error === "default" ? 1 : 0);
    } finally {
      meta.remove();
      resetCellFlagForTests();
    }
  });

  it("the count select offers exactly 1 to 9 and starts at the stored count", async () => {
    renderWithProviders(<Host />);
    const select = await countSelect();

    expect(within(select).getAllByRole("option").map((o) => o.textContent))
      .toEqual(["1", "2", "3", "4", "5", "6", "7", "8", "9"]);
    expect(select).toHaveValue("3");
  });

  it("Save PATCHes only the edited count once and closes the dialog", async () => {
    const user = userEvent.setup();
    relayMock.patch.mockResolvedValue({ configs: {} });
    renderWithProviders(<Host />);
    await user.selectOptions(await countSelect(), "5");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(relayMock.patch).toHaveBeenCalledTimes(1);
    expect(relayMock.patch).toHaveBeenCalledWith("/admin/split-inbox", { account_ids: [ACCOUNT_ID], group_count: 5 });
    await vi.waitFor(() => expect(dialog()).not.toBeInTheDocument());
  });

  it("opens on a fresh read, not the cached split another device has since changed", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["split-inbox", ACCOUNT_ID], { account_id: ACCOUNT_ID, config: { group_count: 2, assignments: {} } });
    renderWithProviders(<Host />, client);
    expect(screen.queryByRole("combobox", { name: "Choose the number of groups" })).not.toBeInTheDocument();
    expect(await countSelect()).toHaveValue("3");
  });

  it("a failed PATCH keeps the dialog open with the relay's error, and Save again resends the same edits", async () => {
    const user = userEvent.setup();
    relayMock.patch
      .mockRejectedValueOnce(new RelayError(403, null, "owner-only endpoint — chatter sessions cannot perform this action"))
      .mockResolvedValueOnce({ configs: {} });
    renderWithProviders(<Host />);
    await user.selectOptions(await countSelect(), "2");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("alert"))
      .toHaveTextContent("owner-only endpoint — chatter sessions cannot perform this action");
    expect(dialog()).toBeInTheDocument();
    await vi.waitFor(() => expect(relayMock.get).toHaveBeenCalledTimes(2));
    expect(await countSelect()).toHaveValue("2");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(relayMock.patch.mock.calls).toEqual([
      ["/admin/split-inbox", { account_ids: [ACCOUNT_ID], group_count: 2 }],
      ["/admin/split-inbox", { account_ids: [ACCOUNT_ID], group_count: 2 }],
    ]);
    await vi.waitFor(() => expect(dialog()).not.toBeInTheDocument());
  });

  it("a 409 shows the relay's error and reloads the form on the current split, so Save again uses it", async () => {
    const user = userEvent.setup();
    rosterMock.rows = ROSTER;
    stored = { ...STORED, chatter_groups: { "c-b": 3 } };
    const conflict = "Split Inbox changed elsewhere: Inbox 3 no longer exists. Review the settings and save again.";
    relayMock.patch.mockRejectedValueOnce(new RelayError(409, { detail: conflict }, conflict)).mockResolvedValueOnce({ configs: {} });
    renderWithProviders(<Host />);
    await countSelect();
    await user.click(within(locksRegion()!).getByRole("button", { name: "Remove lock for Fixture Chatter B" }));
    await tapFan(user, "Fixture Fan Two", 3);
    stored = { group_count: 2, assignments: {} };
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(conflict);
    await vi.waitFor(() => expect(screen.getByRole("combobox", { name: "Choose the number of groups" })).toHaveValue("2"));
    expect(fanGroups("Fixture Fan Two")).toEqual(["1", "2"]);
    expect(fanPicked("Fixture Fan Two")).toBe("1");
    expect(locksRegion()).toBeNull();
    await tapFan(user, "Fixture Fan Two", 2);
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(relayMock.patch.mock.calls).toEqual([
      ["/admin/split-inbox", { account_ids: [ACCOUNT_ID], chatter_groups: { "c-b": null }, assignments: { "200000002": 3 } }],
      ["/admin/split-inbox", { account_ids: [ACCOUNT_ID], assignments: { "200000002": 2 } }],
    ]);
    await vi.waitFor(() => expect(dialog()).not.toBeInTheDocument());
  });

  it("switching to another model while open lists only the opened model's Fans", async () => {
    const OTHER_ID = "100000009";
    const other = [{ id: 200000009, name: "Fixture Fan Nine", accountId: OTHER_ID }];
    const host = (ids: string[], fans: typeof FANS) => <SplitInbox scope={ids.length === 1 ? "model" : "all"} accountIds={ids} open onClose={() => {}} fans={fans} />;
    const { rerender } = renderWithProviders(host([ACCOUNT_ID], FANS));
    await countSelect();
    rerender(host([OTHER_ID], [...other, ...FANS.slice(0, 1)]));
    expect(fansListed()).toEqual(["Fixture Fan One"]);
  });

  it("reassigning one Fan sends only that Fan's move", async () => {
    const user = userEvent.setup();
    relayMock.patch.mockResolvedValue({ configs: {} });
    renderWithProviders(<Host />);
    const count = await countSelect();
    await user.selectOptions(count, "1");
    expect(screen.queryByRole("region", { name: "Reassign fans to different groups" })).not.toBeInTheDocument();

    await user.selectOptions(count, "4");
    expect(fansListed()).toEqual(["Fixture Fan One", "Fixture Fan Two", "Fixture Fan Three"]);
    expect(fanGroups("Fixture Fan Two")).toEqual(["1", "2", "3", "4"]);
    expect(fanPicked("Fixture Fan One")).toBe("2");
    expect(fanPicked("Fixture Fan Two")).toBe("3");

    await tapFan(user, "Fixture Fan Two", 1);
    expect(fanPicked("Fixture Fan Two")).toBe("1");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(relayMock.patch).toHaveBeenCalledTimes(1);
    expect(relayMock.patch).toHaveBeenCalledWith("/admin/split-inbox", {
      account_ids: [ACCOUNT_ID], group_count: 4, assignments: { "200000002": 1 },
    });
    await vi.waitFor(() => expect(dialog()).not.toBeInTheDocument());
  });

  it("lowering N narrows each Fan's choices to the new count and sends just the count", async () => {
    const user = userEvent.setup();
    stored = { group_count: 3, assignments: { "200000001": 2, "200000002": 3 } };
    relayMock.patch.mockResolvedValue({ configs: {} });
    renderWithProviders(<Host />);
    await user.selectOptions(await countSelect(), "2");
    expect(fanGroups("Fixture Fan Two")).toEqual(["1", "2"]);
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(relayMock.patch).toHaveBeenCalledTimes(1);
    expect(relayMock.patch).toHaveBeenCalledWith("/admin/split-inbox", { account_ids: [ACCOUNT_ID], group_count: 2 });
  });

  it("tapping a Fan's home inbox unpins it; the moved dot and the Reset count follow", async () => {
    const user = userEvent.setup();
    relayMock.patch.mockResolvedValue({ configs: {} });
    renderWithProviders(<Host />);
    await countSelect();
    expect([fanMoved("Fixture Fan One"), fanMoved("Fixture Fan Two")]).toEqual([true, false]);
    expect(screen.getByRole("button", { name: "Reset 1 moved fan" })).toBeVisible();

    await tapFan(user, "Fixture Fan Two", 1);
    expect(fanMoved("Fixture Fan Two")).toBe(true);
    expect(screen.getByRole("button", { name: "Reset 2 moved fans" })).toBeVisible();
    await tapFan(user, "Fixture Fan One", 1);
    expect(fanMoved("Fixture Fan One")).toBe(false);
    expect(screen.getByRole("button", { name: "Reset 1 moved fan" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(relayMock.patch).toHaveBeenCalledWith("/admin/split-inbox", {
      account_ids: [ACCOUNT_ID], assignments: { "200000001": null, "200000002": 1 },
    });
  });

  it("Reset sends every moved Fan home, listed or not, and then hides", async () => {
    const user = userEvent.setup();
    stored = { group_count: 3, assignments: { "200000001": 2, "200000098": 3 } };
    relayMock.patch.mockResolvedValue({ configs: {} });
    renderWithProviders(<Host />);
    await countSelect();
    await tapFan(user, "Fixture Fan Three", 1);
    await user.click(screen.getByRole("button", { name: "Reset 3 moved fans" }));
    expect(screen.queryByRole("button", { name: /^Reset/ })).toBeNull();
    expect([fanPicked("Fixture Fan One"), fanPicked("Fixture Fan Three")]).toEqual(["1", "3"]);
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(relayMock.patch).toHaveBeenCalledWith("/admin/split-inbox", {
      account_ids: [ACCOUNT_ID], assignments: { "200000001": null, "200000098": null },
    });
  });

  it("the search box narrows the Fan list by name", async () => {
    const user = userEvent.setup();
    renderWithProviders(<Host />);
    await countSelect();
    await user.type(within(fansRegion()).getByRole("searchbox", { name: "Search fans" }), "tWo");
    expect(fansListed()).toEqual(["Fixture Fan Two"]);
    await user.clear(within(fansRegion()).getByRole("searchbox", { name: "Search fans" }));
    expect(fansListed()).toHaveLength(3);
  });

  it("no binds: no chatter list at all", async () => {
    rosterMock.rows = ROSTER;
    renderWithProviders(<Host />);
    await countSelect();
    expect(locksRegion()).toBeNull();
    expect(screen.queryByRole("region", { name: "Chatters" })).toBeNull();
    expect(screen.queryByText("Fixture Chatter A")).toBeNull();
  });

  it("Locked chatters lists each stored bind with its inbox; Remove sends an unbind", async () => {
    const user = userEvent.setup();
    rosterMock.rows = ROSTER;
    stored = { ...STORED, chatter_groups: { "c-b": 3 } };
    relayMock.patch.mockResolvedValue({ configs: {} });
    renderWithProviders(<Host />);
    await countSelect();
    const rows = within(locksRegion()!).getAllByRole("listitem");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent("Fixture Chatter B");
    expect(rows[0]).toHaveTextContent("Inbox 3");
    await user.click(within(rows[0]).getByRole("button", { name: "Remove lock for Fixture Chatter B" }));
    expect(locksRegion()).toBeNull();
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(relayMock.patch).toHaveBeenCalledWith("/admin/split-inbox", {
      account_ids: [ACCOUNT_ID], chatter_groups: { "c-b": null },
    });
  });

  describe("All Models (more than one Creator)", () => {
    const OTHER_ID = "100000009";
    const IDS = [ACCOUNT_ID, OTHER_ID];
    let splits: Record<string, typeof stored>;
    function AllHost() {
      const [open, setOpen] = useState(true);
      return <SplitInbox scope="all" accountIds={IDS} open={open} onClose={() => setOpen(false)} fans={FANS} />;
    }
    beforeEach(() => {
      splits = {
        [ACCOUNT_ID]: { group_count: 2, assignments: { "200000001": 2 }, chatter_groups: { "c-a": 1 } },
        [OTHER_ID]: { group_count: 3, assignments: { "200000009": 3 }, chatter_groups: { "c-a": 2, "c-x": 1 } },
      };
      relayMock.get.mockImplementation((path: string) => {
        const aid = new URLSearchParams(path.split("?")[1]).get("account_id")!;
        return splits[aid] ? Promise.resolve({ account_id: aid, config: splits[aid] }) : Promise.reject(new Error(path));
      });
    });

    it("applies to every Creator: mixed count, no reassign section or Reset, locks across Creators with Mixed", async () => {
      rosterMock.rows = ROSTER;
      renderWithProviders(<AllHost />);
      const count = await countSelect();
      expect(count).toHaveValue("");
      expect(screen.getByText("Applies to all 2 models and new ones")).toBeInTheDocument();
      expect(screen.getByText("Move single fans from a model's own tab.")).toBeInTheDocument();
      expect(screen.queryByRole("region", { name: "Reassign fans to different groups" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Reset/ })).toBeNull();
      const rows = within(locksRegion()!).getAllByRole("listitem");
      expect(rows.map((r) => r.textContent)).toEqual(["Fixture Chatter AMixedRemove", "Fixture Chatter XInbox 1Remove"]);
    });

    it("closes on no-op Save without a PATCH", async () => {
      const user = userEvent.setup();
      renderWithProviders(<AllHost />);
      await countSelect();
      await user.click(screen.getByRole("button", { name: "Save" }));
      await vi.waitFor(() => expect(dialog()).not.toBeInTheDocument());
      expect(relayMock.patch).not.toHaveBeenCalled();
    });

    it("Save sends one PATCH for every Creator carrying only the edits, and closes", async () => {
      const user = userEvent.setup();
      rosterMock.rows = ROSTER;
      relayMock.patch.mockResolvedValue({ configs: {} });
      renderWithProviders(<AllHost />);
      await user.selectOptions(await countSelect(), "2");
      await user.click(within(locksRegion()!).getByRole("button", { name: "Remove lock for Fixture Chatter X" }));
      await user.click(screen.getByRole("button", { name: "Save" }));

      expect(relayMock.patch.mock.calls).toEqual([
        ["/admin/split-inbox", { account_ids: IDS, group_count: 2, chatter_groups: { "c-x": null }, as_default: true }],
      ]);
      await vi.waitFor(() => expect(dialog()).not.toBeInTheDocument());
    });

    it("a Creator joining while the dialog is open is not a save target", async () => {
      const user = userEvent.setup();
      const LATE = "100000005";
      splits[LATE] = { group_count: 4, assignments: { "200000004": 4 } };
      relayMock.patch.mockResolvedValue({ configs: {} });
      const host = (ids: string[]) => <SplitInbox scope={ids.length === 1 ? "model" : "all"} accountIds={ids} open onClose={() => {}} fans={FANS} />;
      const { rerender } = renderWithProviders(host(IDS));
      await countSelect();
      rerender(host([...IDS, LATE]));
      expect(screen.getByText("Applies to all 2 models and new ones")).toBeInTheDocument();
      await user.selectOptions(await countSelect(), "2");
      await user.click(screen.getByRole("button", { name: "Save" }));

      expect(relayMock.patch.mock.calls).toEqual([["/admin/split-inbox", { account_ids: IDS, group_count: 2, as_default: true }]]);
    });

    it("a failed save keeps the dialog open with the relay's error and the picked count", async () => {
      const user = userEvent.setup();
      relayMock.patch.mockRejectedValue(new RelayError(502, null, "upstream down"));
      renderWithProviders(<AllHost />);
      await user.selectOptions(await countSelect(), "4");
      await user.click(screen.getByRole("button", { name: "Save" }));

      expect(await screen.findByRole("alert")).toHaveTextContent("upstream down");
      expect(relayMock.patch).toHaveBeenCalledTimes(1);
      expect(dialog()).toBeInTheDocument();
      expect(await countSelect()).toHaveValue("4");
    });

    it("a failed read names the Creator and offers no form", async () => {
      delete splits[OTHER_ID];
      renderWithProviders(<AllHost />);
      expect(await screen.findByRole("alert"))
        .toHaveTextContent("Could not load Split Inbox settings for Fixture Creator Nine.");
      expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
      expect(screen.queryByRole("combobox", { name: "Choose the number of groups" })).not.toBeInTheDocument();
    });
  });
});
