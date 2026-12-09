import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: { ...mod.relay, get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  };
});
const accounts = vi.hoisted(() => ({ list: [{ id: "acc-a", nickname: "Creator A", has_session: true }] }));
vi.mock("@/hooks/useAccounts", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/hooks/useAccounts")>();
  return { ...mod, useActiveAccounts: () => accounts.list, useAccounts: () => ({ isLoading: false }) };
});
const rowLoading = vi.hoisted(() => ({ on: false }));
vi.mock("@/hooks/useAccountRow", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/hooks/useAccountRow")>();
  const useAccountRow = (id: string | null) => (rowLoading.on ? undefined : id ? accounts.list.find((a) => a.id === id) ?? null : null);
  return { ...actual, useAccountRow, useAccountCan: (id: string | null, cap: never) => actual.rowCan(useAccountRow(id) as never, cap) };
});

import ReadyMadePanel from "@/components/automations/ReadyMadePanel";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { CAPS_PENDING_REASON } from "@/lib/capabilityPresentation";

const get = relay.get as unknown as Mock;
const del = relay.delete as unknown as Mock;
const patch = relay.patch as unknown as Mock;
const put = relay.put as unknown as Mock;

const rule = (id: number, name: string, extra: Record<string, unknown> = {}) => ({
  id, account_id: "acc-a", kind: "auto_posts", name, every_seconds: 7200, payload: { posts: [{ text: "hi" }] },
  is_enabled: true, next_due_at: null, has_pending_job: false, last_run: null, ...extra,
});

beforeEach(() => {
  accounts.list = [{ id: "acc-a", nickname: "Creator A", has_session: true }];
  get.mockImplementation((path: string) => {
    if (path.startsWith("/admin/automation-rules")) {
      return Promise.resolve({ rules: [rule(1, "Morning feed"), rule(2, "Night feed", { is_enabled: false })] });
    }
    if (path.startsWith("/admin/stats/automation-runs")) {
      return Promise.resolve({ runs: [{ id: 9, kind: "auto_posts", account_id: "acc-a", status: "ok",
        started_at: new Date().toISOString(), stats_json: JSON.stringify({ of_post_id: 4242 }) }] });
    }
    return Promise.resolve({});
  });
  del.mockResolvedValue({});
  patch.mockResolvedValue({});
  put.mockResolvedValue({});
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Auto Post (ReadyMadePanel only=auto_posts)", () => {
  it("has no card heading and lists a table row per rule with its Status switch", async () => {
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    expect(screen.getByRole("heading", { level: 1, name: "Auto Post" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "New auto post" })).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();

    const table = await screen.findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(["Name", "Status", "Schedule", "Next run", "Actions"]);
    await within(table).findByText("Morning feed");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByRole("switch", { name: "Enabled: Morning feed" })).toHaveAttribute("aria-checked", "true");
    expect(within(rows[1]).getByRole("switch", { name: "Enabled: Night feed" })).toHaveAttribute("aria-checked", "false");
    expect(within(rows[0]).getAllByText("Every 2 hours")).toHaveLength(2);
    expect(within(rows[0]).getByText("Free · hi")).toBeTruthy();
    expect(within(rows[0]).getAllByText("Active")).toHaveLength(2);
    expect(within(rows[1]).getAllByText("Paused")).toHaveLength(2);
    expect(within(rows[1]).getByTestId("rule-phone-line")).toHaveTextContent("PausedEvery 2 hours");
    for (const name of ["Run now", "Edit", "Delete"]) expect(within(rows[0]).getByRole("button", { name })).toBeTruthy();
  });

  it("lets the Name cell give way from sm up so Schedule and Next run clear the fixed Actions", async () => {
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    const table = await screen.findByRole("table");
    expect(table).toHaveClass("min-w-[640px]");
    const name = await within(table).findByText("Morning feed");
    expect(name).toHaveAttribute("title", "Morning feed");
    expect(name.closest("td")).toHaveClass("sm:w-full", "sm:max-w-0");
  });

  it.each([false, true])("filters previous runs before the limit (Cells: %s)", async (cells) => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    if (cells) document.head.append(meta);
    resetCellFlagForTests();
    try {
      renderWithProviders(<ReadyMadePanel only="auto_posts" />);
      await waitFor(() => expect(get).toHaveBeenCalledWith(
        "/admin/stats/automation-runs?limit=200&account_id=acc-a&kind=auto_posts",
        expect.objectContaining({ accountId: "acc-a" }),
      ));
      fireEvent.click(await screen.findByRole("button", { name: "Previous runs of Morning feed" }));
      expect(await screen.findByText(/post #4242/)).toBeTruthy();
    } finally {
      meta.remove();
      resetCellFlagForTests();
    }
  });

  it("opens previous runs from the Name cell's chevron", async () => {
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    const chevron = await screen.findByRole("button", { name: "Previous runs of Morning feed" });
    expect(chevron).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(chevron);
    expect(chevron).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText(/post #4242/)).toBeTruthy();
    expect(screen.getByTestId("rule-last-run")).toHaveTextContent("Last run —");
    expect(screen.getByText("Done")).toBeTruthy();
  });

  it("the phone row's ⋯ menu runs, edits, pauses / resumes and deletes", async () => {
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    await screen.findByText("Night feed");
    const more = screen.getByRole("button", { name: "More actions for Night feed" });
    fireEvent.click(more);
    const menu = screen.getByRole("menu");
    expect(within(menu).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Run now", "Edit", "Resume", "Delete"]);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Resume" }));
    expect(screen.queryByRole("menu")).toBeNull();
    await waitFor(() => expect(patch).toHaveBeenCalledWith("/admin/automation-rules/2", { is_enabled: true }, { cellAccountId: "acc-a" }));

    fireEvent.click(screen.getByRole("button", { name: "More actions for Morning feed" }));
    expect(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Pause" })).toBeTruthy();
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Delete" }));
    expect(screen.getByRole("dialog", { name: 'Delete "Morning feed"?' })).toBeTruthy();
  });

  it("an empty list says what a rule does and offers New auto post", async () => {
    get.mockImplementation((path: string) => Promise.resolve(path.startsWith("/admin/automation-rules") ? { rules: [] } : {}));
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    await screen.findByText("No auto posts yet");
    expect(screen.getByText(/publishes one post on its schedule/)).toBeTruthy();
    const ctas = screen.getAllByRole("button", { name: "New auto post" });
    expect(ctas).toHaveLength(2);
    fireEvent.click(ctas[1]);
    expect(screen.getByRole("dialog", { name: /New auto post/ })).toBeTruthy();
  });

  it("Delete asks in a dialog, not window.confirm, and Cancel keeps the rule", async () => {
    const confirm = vi.spyOn(window, "confirm");
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    await screen.findByText("Morning feed");
    const row = screen.getByText("Morning feed").closest("tr")!;

    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));
    let dialog = screen.getByRole("dialog", { name: 'Delete "Morning feed"?' });
    expect(dialog).toHaveTextContent("This stops the schedule.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(del).not.toHaveBeenCalled();

    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));
    dialog = screen.getByRole("dialog", { name: 'Delete "Morning feed"?' });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("/admin/automation-rules/1", { cellAccountId: "acc-a" }));
    expect(confirm).not.toHaveBeenCalled();
  });

  it("Edit opens the rule in the editor dialog", async () => {
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    await screen.findByText("Morning feed");
    fireEvent.click(within(screen.getByText("Morning feed").closest("tr")!).getByRole("button", { name: "Edit" }));
    const dialog = screen.getByRole("dialog", { name: "Edit · Morning feed" });
    expect(within(dialog).getByLabelText("Name")).toHaveValue("Morning feed");
    expect(within(dialog).getByLabelText("Run every")).toHaveValue(2);
  });

  it("shows the creator empty state when no Creator has a live session", () => {
    accounts.list = [];
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    expect(screen.getByText("No creator with a live session")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Connect a creator" })).toHaveAttribute("href", "/creators");
    expect(screen.getByRole("button", { name: "New auto post" })).toBeDisabled();
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("Auto Post on a Creator that can't post", () => {
  const post = () => relay.post as unknown as Mock;
  const FV = "Not yet checked on Fanvue";

  it("Fanvue: New, Run now and turning a rule on grey with the reason and fire nothing; turning one off still works", async () => {
    accounts.list = [{ id: "acc-a", nickname: "Creator A", has_session: true, platform: "fanvue" } as typeof accounts.list[0]];
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    await screen.findByText("Morning feed");
    const add = screen.getByRole("button", { name: "New auto post" });
    expect(add).toHaveAttribute("aria-disabled", "true");
    expect(add).toHaveAttribute("title", FV);
    expect(add).toHaveAttribute("data-oi-reason", "not_built:posts");
    fireEvent.click(add);
    expect(screen.getByRole("status")).toHaveTextContent(FV);
    expect(screen.queryByRole("dialog")).toBeNull();

    for (const run of screen.getAllByRole("button", { name: "Run now" })) {
      expect(run).toHaveAttribute("aria-disabled", "true");
      expect(run).toHaveAttribute("title", FV);
      expect(run).toHaveAttribute("data-oi-reason", "not_built:posts");
      fireEvent.click(run);
      expect(screen.getByRole("status")).toHaveTextContent(FV);
    }
    const off = screen.getByRole("switch", { name: "Enabled: Night feed" });
    expect(off).toHaveAttribute("aria-disabled", "true");
    expect(off).toHaveAttribute("title", FV);
    expect(off).toHaveAttribute("data-oi-reason", "not_built:posts");
    fireEvent.click(off);
    expect(post()).not.toHaveBeenCalled();
    expect(patch).not.toHaveBeenCalled();

    const on = screen.getByRole("switch", { name: "Enabled: Morning feed" });
    expect(on).not.toBeDisabled();
    expect(on).not.toHaveAttribute("aria-disabled");
    expect(on).not.toHaveAttribute("title");
    fireEvent.click(on);
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(patch.mock.calls[0][1]).toEqual({ is_enabled: false });
  });

  it("Fanvue: the editor's Enabled switch can't turn a paused rule on", async () => {
    accounts.list = [{ id: "acc-a", nickname: "Creator A", has_session: true, platform: "fanvue" } as typeof accounts.list[0]];
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    await screen.findByText("Night feed");
    fireEvent.click(within(screen.getByText("Night feed").closest("tr")!).getByRole("button", { name: "Edit" }));
    const sw = within(screen.getByRole("dialog")).getByRole("switch", { name: "Enabled" });
    expect(sw).toHaveAttribute("aria-disabled", "true");
    expect(sw).toHaveAttribute("title", FV);
    fireEvent.click(sw);
    expect(sw).toHaveAttribute("aria-checked", "false");
  });

  it("while the Creator's platform loads, New, Run now and turning a rule on hold with the pending reason", async () => {
    rowLoading.on = true;
    try {
      renderWithProviders(<ReadyMadePanel only="auto_posts" />);
      await screen.findByText("Morning feed");
      const add = screen.getByRole("button", { name: "New auto post" });
      expect(add).toHaveAttribute("aria-disabled", "true");
      expect(add).toHaveAttribute("title", CAPS_PENDING_REASON);
      for (const run of screen.getAllByRole("button", { name: "Run now" })) expect(run).toHaveAttribute("aria-disabled", "true");
      expect(screen.getByRole("switch", { name: "Enabled: Night feed" })).toHaveAttribute("aria-disabled", "true");
    } finally {
      rowLoading.on = false;
    }
  });

  it.each(["fansly", "onlyfans"])("%s: New, Run now and the switches stay live", async (platform) => {
    accounts.list = [{ id: "acc-a", nickname: "Creator A", has_session: true, platform } as typeof accounts.list[0]];
    renderWithProviders(<ReadyMadePanel only="auto_posts" />);
    await screen.findByText("Morning feed");
    expect(screen.getByRole("button", { name: "New auto post" })).not.toBeDisabled();
    for (const run of screen.getAllByRole("button", { name: "Run now" })) expect(run).not.toBeDisabled();
    expect(screen.getByRole("switch", { name: "Enabled: Night feed" })).not.toBeDisabled();
    expect(screen.getByRole("button", { name: "New auto post" })).not.toHaveAttribute("title");
  });
});
