import { vaultDupeHint } from "@/components/settings/AutoStoriesTab";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: { ...mod.relay, get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  };
});
const creators = vi.hoisted(() => ({ list: [{ id: "acc-a", nickname: "Creator A", has_session: true }] }));
vi.mock("@/hooks/useAccounts", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/hooks/useAccounts")>();
  return {
    ...mod,
    useActiveAccounts: () => creators.list,
    useAccounts: () => ({ isLoading: false }),
  };
});
const rowLoading = vi.hoisted(() => ({ on: false }));
vi.mock("@/hooks/useAccountRow", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/hooks/useAccountRow")>();
  const useAccountRow = (id: string | null) => (rowLoading.on ? undefined : id ? creators.list.find((a) => a.id === id) ?? null : null);
  return { ...actual, useAccountRow, useAccountCan: (id: string | null, cap: never) => actual.rowCan(useAccountRow(id) as never, cap) };
});
vi.mock("@/hooks/useVaultMedia", () => ({
  useVaultListsRevalidated: () => ({ isLoading: false, isFetching: false, refresh: vi.fn(), data: { list: [{ id: 5, name: "Teasers", photosCount: 3 }] } }),
}));
vi.mock("@/components/chat/VaultPicker", () => ({ VaultPicker: () => null }));

import AutoStoriesTab from "@/components/settings/AutoStoriesTab";
import { AgentBridgeProvider, createAgentBridge } from "@/components/assistant/agentBridge";
import { DO_FLOWS } from "@/components/assistant/doFlows";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { CAPS_PENDING_REASON } from "@/lib/capabilityPresentation";

const get = relay.get as unknown as Mock;
const patch = relay.patch as unknown as Mock;
const del = relay.delete as unknown as Mock;

const RULE = {
  id: 7, account_id: "acc-a", kind: "auto_stories", name: "Auto stories", is_enabled: true, every_seconds: null,
  trigger: { daily_at: ["09:00"] }, payload: { folder_id: 5, per_run: 2, hours_to_live: 6, remove_vault_dupe: true },
  quiet_hours: null, created_at: null, last_run: null, next_due_at: null, has_pending_job: false,
};

const seeded = () => waitFor(() => expect(screen.getByLabelText("Stories per run")).toHaveValue(2));

function mockRules(rules: unknown[]) {
  get.mockImplementation((path: string) =>
    path.startsWith("/admin/automation-rules") ? Promise.resolve({ rules }) : Promise.resolve({}));
}

beforeEach(() => {
  patch.mockResolvedValue({});
  del.mockResolvedValue({});
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  creators.list = creators.list.slice(0, 1);
  window.history.replaceState(null, "", "/");
});

describe("Auto Story (AutoStoriesTab)", () => {
  it("has the page header, the four blocks and Save when new", async () => {
    mockRules([]);
    renderWithProviders(<AutoStoriesTab />);
    const bar = screen.getByRole("banner");
    expect(within(bar).getByRole("heading", { level: 1, name: "Auto Story" })).toBeTruthy();
    fireEvent.click(within(bar).getByRole("button", { name: "Learn" }));
    expect(screen.getByRole("note")).toHaveTextContent(/random photos from a vault folder/);
    expect(await within(bar).findByText("Not saved")).toBeTruthy();
    expect(within(bar).getByRole("button", { name: "Save" })).toBeTruthy();

    fireEvent.click(within(bar).getByRole("button", { name: "More actions" }));
    expect(screen.getByRole("menuitem", { name: "Edit raw JSON" })).toBeDisabled();
    expect(screen.getByRole("menuitem", { name: "Run now" })).toBeDisabled();

    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent))
      .toEqual(["Source", "When to post (choose one)", "Stories", "Vault clean-up"]);

    const clock = screen.getByRole("radio", { name: "At set times each day" });
    const every = screen.getByRole("radio", { name: "Every few hours" });
    expect(clock).toHaveAttribute("aria-checked", "true");
    expect(clock.className).toContain("bg-selected/40");
    expect(clock.className).not.toMatch(/#[0-9a-f]{3,6}/i);
    fireEvent.click(every);
    expect(every).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("spinbutton", { name: "Every N hours" })).toHaveValue(6);
  });

  it("switched to a Creator whose rules haven't loaded, the last Creator's rule is never written", async () => {
    creators.list = [...creators.list, { id: "acc-b", nickname: "Creator B", has_session: true }];
    get.mockImplementation((path: string) => {
      if (!path.startsWith("/admin/automation-rules")) return Promise.resolve({});
      return path.includes("acc-b") ? new Promise(() => {}) : Promise.resolve({ rules: [RULE] });
    });
    renderWithProviders(<AutoStoriesTab />);
    await seeded();
    await act(async () => {
      window.history.replaceState(null, "", "/?creator=acc-b");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    await waitFor(() => expect(get.mock.calls.some(([p]) => String(p).includes("acc-b"))).toBe(true));
    const bar = screen.getByRole("banner");
    const sw = within(bar).getByRole("switch", { name: "Auto Story" });
    expect(sw).toBeDisabled();
    expect(within(bar).getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.click(sw);
    fireEvent.click(within(bar).getByRole("button", { name: "Save" }));
    fireEvent.click(within(bar).getByRole("button", { name: "More actions" }));
    for (const name of ["Run now", "Edit raw JSON", "Delete"]) expect(screen.getByRole("menuitem", { name })).toBeDisabled();
    await new Promise((r) => setTimeout(r, 20));
    expect(patch).not.toHaveBeenCalled();
    expect(relay.post as unknown as Mock).not.toHaveBeenCalled();
  });

  it("with no rule the header switch only rides the create", async () => {
    mockRules([]);
    const post = relay.post as unknown as Mock;
    post.mockResolvedValue({ ...RULE, is_enabled: false });
    renderWithProviders(<AutoStoriesTab />);
    const sw = within(screen.getByRole("banner")).getByRole("switch", { name: "Auto Story" });
    await waitFor(() => expect(sw).not.toBeDisabled());
    expect(sw).toHaveAttribute("aria-checked", "true");
    fireEvent.click(sw);
    expect(sw).toHaveAttribute("aria-checked", "false");
    expect(patch).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("combobox", { name: "Vault folder" }));
    fireEvent.click(screen.getByRole("option", { name: /Teasers/ }));
    fireEvent.click(within(screen.getByRole("banner")).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1]).toMatchObject({ kind: "auto_stories", is_enabled: false, payload: { folder_id: 5 } });
  });

  it("the header switch saves at once (is_enabled alone); clean-up saves with the form", async () => {
    mockRules([RULE]);
    renderWithProviders(<AutoStoriesTab />);
    const bar = screen.getByRole("banner");
    const save = within(bar).getByRole("button", { name: "Save" });
    await seeded();
    const sw = within(bar).getByRole("switch", { name: "Auto Story" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    expect(within(bar).getByText("On")).toBeTruthy();

    fireEvent.click(sw);
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(patch.mock.calls[0]).toEqual(["/admin/automation-rules/7", { is_enabled: false }, { cellAccountId: "acc-a" }]);
    await waitFor(() => expect(within(bar).getByText("Off")).toBeTruthy());

    const dupe = screen.getByRole("switch", { name: "Remove the re-uploaded copy from the vault" });
    expect(dupe).toHaveAttribute("aria-checked", "true");
    fireEvent.click(dupe);
    expect(patch).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(save).not.toBeDisabled());
    fireEvent.click(save);
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
    const [path, body] = patch.mock.calls[1];
    expect(path).toBe("/admin/automation-rules/7");
    expect(body).toMatchObject({ is_enabled: false, payload: { folder_id: 5, remove_vault_dupe: false } });
  });

  it("a failed switch flips back and says why", async () => {
    mockRules([RULE]);
    patch.mockRejectedValueOnce(new Error("rule refused"));
    renderWithProviders(<AutoStoriesTab />);
    await seeded();
    const sw = within(screen.getByRole("banner")).getByRole("switch", { name: "Auto Story" });
    fireEvent.click(sw);
    expect(await screen.findByText(/Couldn.t switch Auto Story: rule refused/)).toBeTruthy();
    expect(sw).toHaveAttribute("aria-checked", "true");
  });

  it("Edit raw JSON opens from the More actions menu once the rule exists", async () => {
    mockRules([RULE]);
    renderWithProviders(<AutoStoriesTab />);
    await seeded();
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Edit raw JSON" }));
    expect(await screen.findByRole("dialog")).toHaveTextContent(/rule #7/);
  });

  it("Delete asks in a dialog, not window.confirm", async () => {
    const confirm = vi.spyOn(window, "confirm");
    mockRules([RULE]);
    renderWithProviders(<AutoStoriesTab />);
    await seeded();
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    const dialog = screen.getByRole("dialog", { name: "Delete this automation?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("/admin/automation-rules/7", { cellAccountId: "acc-a" }));
    expect(confirm).not.toHaveBeenCalled();
  });
});

describe("Auto Story on the help bot's agent bridge (D13)", () => {
  const SLOTS = {
    folder: { id: "5", name: "Teasers", photos: 3 }, mode: "clock" as const, times: ["09:00", "20:00"], every_hours: 6,
    per_run: 2, hours_to_live: 12, max_runs: 30,
  };
  const signal = () => new AbortController().signal;

  it("registers as a NEW, clean editor; the played steps save a new rule OFF through Save's own POST", async () => {
    mockRules([]);
    const post = relay.post as unknown as Mock;
    post.mockResolvedValue({ ...RULE, is_enabled: false });
    const bridge = createAgentBridge();
    renderWithProviders(<AgentBridgeProvider bridge={bridge}><AutoStoriesTab /></AgentBridgeProvider>);
    const editor = await bridge.waitFor(() => bridge.anyEditor("auto_stories", "acc-a"), 2000, signal());
    expect(editor.isNew).toBe(true);
    expect(bridge.hasEditor()).toBe(false);
    const steps = DO_FLOWS.auto_story.toActions(SLOTS);
    for (const id of ["story-folder", "story-mode-clock", "story-mode-interval", "story-time-0", "story-per-run", "story-ttl",
      "story-max-runs", "story-enabled", "story-save"]) {
      expect(document.getElementById(id), id).toBeTruthy();
    }
    for (const step of steps) if (typeof step.action !== "string") act(() => editor.dispatch(step.action as never));
    expect(bridge.hasEditor()).toBe(true);
    expect(screen.getByLabelText("Time 2")).toHaveValue("20:00");
    let res: Awaited<ReturnType<typeof editor.save>> | undefined;
    await act(async () => { res = await editor.save(); });
    expect(res).toEqual({ ok: true });
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0][1]).toMatchObject({
      kind: "auto_stories", is_enabled: false,
      trigger: { daily_at: ["09:00", "20:00"], max_runs: 30 },
      payload: { folder_id: 5, per_run: 2, hours_to_live: 12 },
    });
  });

  it("a rule made elsewhere since the page loaded: the save re-reads and refuses, nothing POSTed", async () => {
    mockRules([]);
    const post = relay.post as unknown as Mock;
    const bridge = createAgentBridge();
    renderWithProviders(<AgentBridgeProvider bridge={bridge}><AutoStoriesTab /></AgentBridgeProvider>);
    const editor = await bridge.waitFor(() => bridge.anyEditor("auto_stories", "acc-a"), 2000, signal());
    for (const step of DO_FLOWS.auto_story.toActions(SLOTS)) {
      if (typeof step.action !== "string") act(() => editor.dispatch(step.action as never));
    }
    mockRules([RULE]);
    let res: Awaited<ReturnType<typeof editor.save>> | undefined;
    await act(async () => { res = await editor.save(); });
    expect(res).toMatchObject({ ok: false, reason: expect.stringContaining("already set up") });
    expect(post).not.toHaveBeenCalled();
  });

  it("with a rule already there it is not new and its save refuses (one per account)", async () => {
    mockRules([RULE]);
    const post = relay.post as unknown as Mock;
    const bridge = createAgentBridge();
    renderWithProviders(<AgentBridgeProvider bridge={bridge}><AutoStoriesTab /></AgentBridgeProvider>);
    await seeded();
    const editor = await bridge.waitFor(() => bridge.anyEditor("auto_stories", "acc-a"), 2000, signal());
    expect(editor.isNew).toBe(false);
    expect(bridge.editor("auto_stories", "acc-a")).toBeNull();
    let res: Awaited<ReturnType<typeof editor.save>> | undefined;
    await act(async () => { res = await editor.save(); });
    expect(res).toMatchObject({ ok: false, reason: expect.stringContaining("already set up") });
    expect(post).not.toHaveBeenCalled();
  });
});

describe("Auto Story on a Creator without stories", () => {
  const post = () => relay.post as unknown as Mock;
  const as = (platform: string) => { creators.list = [{ ...creators.list[0], platform } as typeof creators.list[0]]; };
  afterEach(() => {
    rowLoading.on = false;
    creators.list = [{ id: "acc-a", nickname: "Creator A", has_session: true }];
  });

  it("while the Creator's platform loads, the switch keeps its value but Save, the switch and Run now hold", async () => {
    rowLoading.on = true;
    mockRules([RULE]);
    renderWithProviders(<AutoStoriesTab />);
    await seeded();
    const bar = screen.getByRole("banner");
    const sw = within(bar).getByRole("switch", { name: "Auto Story" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    for (const el of [sw, within(bar).getByRole("button", { name: "Save" })]) {
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAttribute("title", CAPS_PENDING_REASON);
      expect(el).toHaveAttribute("data-oi-reason", "caps_pending:stories");
      fireEvent.click(el);
    }
    fireEvent.click(within(bar).getByRole("button", { name: "More actions" }));
    expect(screen.getByRole("menuitem", { name: "Run now" })).toHaveAttribute("aria-disabled", "true");
    expect(patch).not.toHaveBeenCalled();
    expect(post()).not.toHaveBeenCalled();
  });

  it.each([
    ["fansly", "Fansly has no stories", "platform_lacks:stories"],
    ["fanvue", "Not yet checked on Fanvue", "not_built:stories"],
  ])("%s: a paused rule's switch, Run now and Save grey with %j + code and fire nothing", async (platform, reason, code) => {
    as(platform);
    mockRules([{ ...RULE, is_enabled: false }]);
    renderWithProviders(<AutoStoriesTab />);
    await seeded();
    const bar = screen.getByRole("banner");
    const sw = within(bar).getByRole("switch", { name: "Auto Story" });
    await waitFor(() => expect(sw).toHaveAttribute("title", reason));
    expect(sw).toHaveAttribute("aria-disabled", "true");
    expect(sw).toHaveAttribute("data-oi-reason", code);
    fireEvent.click(sw);
    expect(screen.getByRole("status")).toHaveTextContent(reason);
    expect(sw).toHaveAttribute("aria-checked", "false");
    fireEvent.click(within(bar).getByRole("button", { name: "More actions" }));
    const run = screen.getByRole("menuitem", { name: "Run now" });
    expect(run).toHaveAttribute("aria-disabled", "true");
    expect(run).toHaveAttribute("title", reason);
    expect(run).toHaveAttribute("data-oi-reason", code);
    fireEvent.click(run);
    expect(screen.getByRole("status")).toHaveTextContent(reason);
    const save = within(bar).getByRole("button", { name: "Save" });
    expect(save).toHaveAttribute("aria-disabled", "true");
    expect(save).toHaveAttribute("data-oi-reason", code);
    fireEvent.click(save);
    expect(screen.getByRole("status")).toHaveTextContent(reason);
    expect(patch).not.toHaveBeenCalled();
    expect(post()).not.toHaveBeenCalled();
    expect(del).not.toHaveBeenCalled();
  });

  it.each([
    ["fansly", "Fansly has no stories"],
    ["fanvue", "Not yet checked on Fanvue"],
  ])("%s, no rule yet: the switch shows off and Save greys with %j; nothing is created", async (platform, reason) => {
    as(platform);
    mockRules([]);
    renderWithProviders(<AutoStoriesTab />);
    const bar = screen.getByRole("banner");
    const sw = within(bar).getByRole("switch", { name: "Auto Story" });
    await waitFor(() => expect(sw).toHaveAttribute("title", reason));
    expect(sw).toHaveAttribute("aria-disabled", "true");
    expect(sw).toHaveAttribute("aria-checked", "false");
    fireEvent.click(screen.getByRole("combobox", { name: "Vault folder" }));
    fireEvent.click(screen.getByRole("option", { name: /Teasers/ }));
    const save = within(bar).getByRole("button", { name: "Save" });
    expect(save).toHaveAttribute("title", reason);
    fireEvent.click(save);
    expect(screen.getByRole("status")).toHaveTextContent(reason);
    expect(screen.queryByText(/Pick a vault folder/)).toBeNull();
    expect(post()).not.toHaveBeenCalled();
  });

  it("Fanvue: an enabled rule can still be switched off", async () => {
    as("fanvue");
    mockRules([RULE]);
    renderWithProviders(<AutoStoriesTab />);
    await seeded();
    const sw = within(screen.getByRole("banner")).getByRole("switch", { name: "Auto Story" });
    await waitFor(() => expect(sw).not.toBeDisabled());
    fireEvent.click(sw);
    await waitFor(() => expect(patch).toHaveBeenCalledWith("/admin/automation-rules/7", { is_enabled: false }, { cellAccountId: "acc-a" }));
    expect(sw).toHaveAttribute("aria-disabled", "true");
    expect(sw).toHaveAttribute("title", "Not yet checked on Fanvue");
  });

  it("OnlyFans: the switch and Run now carry no reason", async () => {
    as("onlyfans");
    mockRules([{ ...RULE, is_enabled: false }]);
    renderWithProviders(<AutoStoriesTab />);
    await seeded();
    const bar = screen.getByRole("banner");
    const sw = within(bar).getByRole("switch", { name: "Auto Story" });
    await waitFor(() => expect(sw).not.toBeDisabled());
    expect(sw).not.toHaveAttribute("title");
    expect(sw).not.toHaveAttribute("data-oi-reason");
    expect(within(bar).getByRole("button", { name: "Save" })).not.toHaveAttribute("aria-disabled");
    fireEvent.click(within(bar).getByRole("button", { name: "More actions" }));
    const run = screen.getByRole("menuitem", { name: "Run now" });
    expect(run).not.toBeDisabled();
    expect(run).not.toHaveAttribute("aria-disabled");
    expect(run).not.toHaveAttribute("data-oi-reason");
  });
});

describe("Auto story copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["vault dupe hint", vaultDupeHint, "onlyfans", "Every story re-uploads its photo (OnlyFans requires it), leaving a duplicate in your vault. This hides that duplicate automatically once it finishes processing — your live story is unaffected."],
    ["vault dupe hint", vaultDupeHint, "privacy", "Every story re-uploads its photo (privacy.com.br requires it), leaving a duplicate in your vault. This hides that duplicate automatically once it finishes processing — your live story is unaffected."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
