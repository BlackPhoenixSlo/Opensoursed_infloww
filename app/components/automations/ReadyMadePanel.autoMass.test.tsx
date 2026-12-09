import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: { ...mod.relay, get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  };
});
vi.mock("@/hooks/useAccounts", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/hooks/useAccounts")>();
  return {
    ...mod,
    useActiveAccounts: () => [{ id: "acc-a", nickname: "Creator A", has_session: true }],
    useAccounts: () => ({ isLoading: false }),
  };
});

import ReadyMadePanel from "@/components/automations/ReadyMadePanel";
import { AgentBridgeProvider, createAgentBridge } from "@/components/assistant/agentBridge";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { relay } from "@/lib/relay";
import { CAPS_PENDING_REASON } from "@/lib/capabilityPresentation";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

const get = relay.get as unknown as Mock;

function renderOn(platform: string, bridge = createAgentBridge()) {
  const client = makeTestQueryClient();
  client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "acc-a", nickname: "Creator A", platform }]);
  return renderWithProviders(<AgentBridgeProvider bridge={bridge}><ReadyMadePanel only="mass_premade" /></AgentBridgeProvider>, client);
}

const rule = (id: number, kind: string, name: string) => ({
  id, account_id: "acc-a", kind, name, every_seconds: 86400, payload: { messages: [{ text: "hi" }] },
  is_enabled: true, next_due_at: null, has_pending_job: false, last_run: null,
});

beforeEach(() => {
  get.mockImplementation((path: string) => {
    if (path.startsWith("/admin/automation-rules")) {
      return Promise.resolve({ rules: [rule(1, "mass_premade", "Evening tease"), rule(2, "auto_posts", "Feed")] });
    }
    if (path.startsWith("/admin/stats/automation-runs")) return Promise.resolve({ runs: [] });
    return Promise.resolve({});
  });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Auto Mass (ReadyMadePanel only=mass_premade)", () => {
  it("is the Auto Mass page: header, Learn's blurb, no tab strip, only mass_premade rules", async () => {
    renderWithProviders(<ReadyMadePanel only="mass_premade" />);
    const bar = screen.getByRole("banner");
    expect(within(bar).getByRole("heading", { level: 1, name: "Auto Mass" })).toBeTruthy();
    expect(within(bar).queryByRole("combobox", { name: "Creator" })).toBeNull();
    const column = screen.getByTestId("of-creator-column");
    expect(bar.compareDocumentPosition(column) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(column).getByRole("button", { name: /Creator A/ })).toHaveAttribute("aria-current", "true");
    fireEvent.click(within(bar).getByRole("button", { name: "Learn" }));
    expect(screen.getByRole("note")).toHaveTextContent(/same OF mass message path as Smart Messages/);

    expect(await screen.findByText("Evening tease")).toBeTruthy();
    expect(column.nextElementSibling!.contains(screen.getByText("Evening tease"))).toBe(true);
    expect(screen.queryByText("Feed")).toBeNull();
    expect(screen.queryByRole("button", { name: /Mass Premade/ })).toBeNull();
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
  });

  it("the header's New auto mass opens the auto mass message editor dialog", async () => {
    renderOn("onlyfans");
    await screen.findByText("Evening tease");
    fireEvent.click(screen.getByRole("button", { name: "New auto mass" }));
    const dialog = screen.getByRole("dialog", { name: "New auto mass message" });
    expect(within(dialog).getByRole("group", { name: "Message" })).toBeTruthy();
    expect(within(dialog).getByPlaceholderText(/broadcast text/i)).toBeTruthy();
    expect(within(dialog).getByRole("switch", { name: "Enabled" })).toHaveAttribute("aria-checked", "true");
    expect(within(dialog).getByRole("combobox", { name: "Interval unit" })).toHaveTextContent("hours");
  });

  const OFF = "Not yet checked on Fanvue";
  const offRule = { ...rule(1, "mass_premade", "Evening tease"), is_enabled: false };
  const controls = async () => {
    await screen.findByText("Evening tease");
    const row = screen.getByText("Evening tease").closest("tr")!;
    return {
      fresh: screen.getByRole("button", { name: "New auto mass" }),
      on: within(row).getByRole("switch", { name: "Enabled: Evening tease" }),
      run: within(row).getByRole("button", { name: "Run now" }),
    };
  };

  it("Fanvue: New, switching on and Run now are greyed with the reason; Edit and Delete stay", async () => {
    get.mockImplementation((path: string) => path.startsWith("/admin/automation-rules")
      ? Promise.resolve({ rules: [offRule] }) : Promise.resolve({ runs: [] }));
    renderOn("fanvue");
    const c = await controls();
    for (const el of [c.fresh, c.run, c.on]) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAttribute("title", OFF);
      expect(el).toHaveAttribute("data-oi-reason", "not_built:ready_made_mass");
      fireEvent.click(el);
      expect(screen.getByRole("status")).toHaveTextContent(OFF);
    }
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(relay.patch).not.toHaveBeenCalled();
    expect(relay.post).not.toHaveBeenCalled();
    const row = screen.getByText("Evening tease").closest("tr")!;
    for (const name of ["Edit", "Delete"]) expect(within(row).getByRole("button", { name })).toBeEnabled();
    for (const name of ["Run now", "Resume"]) {
      fireEvent.click(within(row).getByRole("button", { name: "More actions for Evening tease" }));
      const item = within(screen.getByRole("menu")).getByRole("menuitem", { name });
      expect(item).toHaveAttribute("aria-disabled", "true");
      expect(item).toHaveAttribute("title", OFF);
      expect(item).toHaveAttribute("data-oi-reason", "not_built:ready_made_mass");
      fireEvent.click(item);
      expect(screen.queryByRole("menu")).toBeNull();
      const note = screen.getByRole("status");
      expect(note).toHaveTextContent(OFF);
      const line = within(row).getByTestId("rule-phone-line");
      expect(note.parentElement).toBe(line.parentElement);
      expect(line.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(note).toHaveClass("static");
      expect(note).not.toHaveClass("absolute");
    }
    expect(relay.patch).not.toHaveBeenCalled();
    expect(relay.post).not.toHaveBeenCalled();
  });

  it("Fanvue: the row Run now note opens beside the button, not below it where the table's scroll box clips it", async () => {
    get.mockImplementation((path: string) => path.startsWith("/admin/automation-rules")
      ? Promise.resolve({ rules: [offRule] }) : Promise.resolve({ runs: [] }));
    renderOn("fanvue");
    fireEvent.click((await controls()).run);
    const note = screen.getByRole("status");
    expect(note).toHaveTextContent(OFF);
    expect(note).toHaveClass("absolute", "right-full", "top-1/2", "-translate-y-1/2");
    expect(note).not.toHaveClass("top-full");
  });

  it("Fanvue: an enabled rule can still be switched off", async () => {
    renderOn("fanvue");
    const c = await controls();
    expect(c.on).toBeEnabled();
  });

  it.each(["onlyfans", "fansly"])("%s: New, the switch and Run now stay enabled with no reason", async (p) => {
    get.mockImplementation((path: string) => path.startsWith("/admin/automation-rules")
      ? Promise.resolve({ rules: [offRule] }) : Promise.resolve({ runs: [] }));
    renderOn(p);
    const c = await controls();
    for (const el of [c.fresh, c.on, c.run]) {
      expect(el).toBeEnabled();
      expect(el).not.toHaveAttribute("title");
      expect(el).not.toHaveAttribute("data-oi-reason");
      expect(el).not.toHaveAttribute("aria-disabled");
    }
  });

  it("an unresolved roster holds switching on and Run now with the still-checking reason", async () => {
    get.mockImplementation((path: string) => path.startsWith("/admin/automation-rules")
      ? Promise.resolve({ rules: [offRule] }) : Promise.resolve({ runs: [] }));
    renderWithProviders(<ReadyMadePanel only="mass_premade" />);
    const c = await controls();
    for (const el of [c.fresh, c.run, c.on]) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAttribute("title", CAPS_PENDING_REASON);
      expect(el).toHaveAttribute("data-oi-reason", "caps_pending:ready_made_mass");
    }
  });

  const offRules = () => get.mockImplementation((path: string) => path.startsWith("/admin/automation-rules")
    ? Promise.resolve({ rules: [offRule] }) : Promise.resolve({ runs: [] }));
  const editDialog = async () => {
    await screen.findByText("Evening tease");
    fireEvent.click(within(screen.getByText("Evening tease").closest("tr")!).getByRole("button", { name: "Edit" }));
    return screen.getByRole("dialog", { name: "Edit · Evening tease" });
  };

  it("Fanvue: editing a paused rule keeps its Enabled switch off with the reason; Dry run and Save stay", async () => {
    offRules();
    renderOn("fanvue");
    const dialog = await editDialog();
    const on = within(dialog).getByRole("switch", { name: "Enabled" });
    expect(on).toHaveAttribute("aria-disabled", "true");
    expect(on).toHaveAttribute("title", OFF);
    expect(on).toHaveAttribute("data-oi-reason", "not_built:ready_made_mass");
    fireEvent.click(on);
    expect(on).toHaveAttribute("aria-checked", "false");
    expect(within(dialog).getByText(OFF)).toBeTruthy();
    expect(within(dialog).getByRole("switch", { name: "Dry run" })).toBeEnabled();
  });

  it("Fanvue: editing an enabled rule leaves Enabled live so it can be paused", async () => {
    renderOn("fanvue");
    const on = within(await editDialog()).getByRole("switch", { name: "Enabled" });
    expect(on).toBeEnabled();
    expect(on).not.toHaveAttribute("aria-disabled");
    expect(on).not.toHaveAttribute("title");
  });

  it.each([["fanvue", false], ["onlyfans", true]])("%s: the agent's open-new opens an editor → %s", async (p, opens) => {
    offRules();
    const bridge = createAgentBridge();
    renderOn(p, bridge);
    await screen.findByText("Evening tease");
    act(() => bridge.panel("mass_premade", "acc-a")!.openNew());
    expect(screen.queryByRole("dialog", { name: "New auto mass message" }) !== null).toBe(opens);
  });
});
