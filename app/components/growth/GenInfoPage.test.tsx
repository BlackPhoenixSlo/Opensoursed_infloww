import { landsOnLead } from "@/components/growth/GenInfoPage";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { QueryClient } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay,
      get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(),
      delete: vi.fn(), uploadFile: vi.fn(),
    },
  };
});
vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => [{ id: "acc-a", nickname: "Creator A", has_session: true }],
  useAccounts: () => ({ isLoading: false }),
}));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));

import GenInfoPage from "@/components/growth/GenInfoPage";
import { relay } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const relayPatch = relay.patch as unknown as Mock;

const rule = (is_enabled: boolean, last_run: unknown = null, payload: Record<string, unknown> = {}) => ({
  id: 7, account_id: "acc-a", name: "Generate fan profiles", kind: "gen_info", is_enabled,
  every_seconds: 86400, trigger: { every_seconds: 86400 }, payload,
  quiet_hours: null, created_at: null, last_run, next_due_at: null, has_pending_job: false,
});

let client: QueryClient;
beforeEach(() => {
  client = makeTestQueryClient();
  relayGet.mockReset();
  relayPost.mockReset();
  relayPost.mockResolvedValue({ action: "created", enqueued_job_id: 42 });
  relayPatch.mockReset();
  relayPatch.mockResolvedValue({});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const mount = (rules: unknown[] | Promise<never>) => {
  relayGet.mockImplementation((path: string) =>
    String(path).startsWith("/admin/automation-rules")
      ? (Array.isArray(rules) ? Promise.resolve({ rules: rules.slice() }) : rules)
      : Promise.resolve({}));
  renderWithProviders(<GenInfoPage />, client);
};
const theSwitch = () => within(screen.getByRole("banner")).getByRole("switch", { name: "Gen-Info" }) as HTMLButtonElement;
const lazyBox = () => screen.getByRole("checkbox", { name: "Lazy profiling (saves AI credits)" }) as HTMLInputElement;
const callsTo = (path: string) => relayPost.mock.calls.filter((c) => String(c[0]) === path);

describe("Gen-Info page", () => {
  it("turns the gen_info kind on through the server switch, sending nothing else", async () => {
    mount([]);
    await waitFor(() => expect(theSwitch().disabled).toBe(false));
    expect(theSwitch().getAttribute("aria-checked")).toBe("false");
    expect(screen.getByText(/Every day, reads your fans/)).toBeTruthy();
    await act(async () => { fireEvent.click(theSwitch()); });
    await waitFor(() => expect(callsTo("/admin/automation-rules/switch").length).toBe(1));
    expect(callsTo("/admin/automation-rules/switch")[0][1]).toEqual({ account_id: "acc-a", kind: "gen_info", enable: true });
    expect(relayPost).toHaveBeenCalledTimes(1);
  });

  it("shows a running rule as on, with its last run, and switches it off", async () => {
    mount([rule(true, {
      status: "ok", started_at: "2026-10-18T10:00:00Z", completed_at: "2026-10-18T10:01:00Z",
      error_text: null, stats: { generated: 3 },
    })]);
    await waitFor(() => expect(theSwitch().getAttribute("aria-checked")).toBe("true"));
    expect(within(screen.getByRole("banner")).getByText("On")).toBeTruthy();
    expect(screen.getByText(/3 fans updated/)).toBeTruthy();
    await act(async () => { fireEvent.click(theSwitch()); });
    await waitFor(() => expect(callsTo("/admin/automation-rules/switch").length).toBe(1));
    expect(callsTo("/admin/automation-rules/switch")[0][1]).toEqual({ account_id: "acc-a", kind: "gen_info", enable: false });
  });

  it("claims nothing and writes nothing before the rules are read", async () => {
    mount(new Promise<never>(() => {}));
    await screen.findByText(/Every day, reads your fans/);
    expect(theSwitch().disabled).toBe(true);
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("Lazy profiling starts checked and unticking it merges into the rule's payload", async () => {
    mount([rule(true, null, { limit: 150 })]);
    await waitFor(() => expect(lazyBox().disabled).toBe(false));
    expect(lazyBox().checked).toBe(true);
    await act(async () => { fireEvent.click(lazyBox()); });
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    expect(relayPatch.mock.calls[0][0]).toBe("/admin/automation-rules/7");
    expect(relayPatch.mock.calls[0][1]).toEqual({ payload: { limit: 150, lazy_profiling: false } });
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("Lazy profiling shows the stored flag and unticks it", async () => {
    mount([rule(true, null, { lazy_profiling: true })]);
    await waitFor(() => expect(lazyBox().disabled).toBe(false));
    expect(lazyBox().checked).toBe(true);
    await act(async () => { fireEvent.click(lazyBox()); });
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    expect(relayPatch.mock.calls[0][1]).toEqual({ payload: { lazy_profiling: false } });
  });

  it("Lazy profiling is disabled with a hint until a Gen-Info rule exists", async () => {
    mount([]);
    await screen.findByText(/Turn Gen-Info on once/);
    expect(lazyBox().disabled).toBe(true);
    expect(lazyBox().checked).toBe(true);
  });

  it("runs the old fans once: process_old_fans over the 100 most recent, pushed to OnlyFans", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mount([]);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Also run on old fans" })); });
    await waitFor(() => expect(callsTo("/admin/automation/enqueue").length).toBe(1));
    expect(callsTo("/admin/automation/enqueue")[0][1]).toEqual({
      account_id: "acc-a", kind: "process_old_fans",
      payload: { recent_limit: 100, recent_by: "subscribed", push_to_of: true },
    });
    expect(await screen.findByText(/job #42/)).toBeTruthy();
  });
});

describe("Gen-Info copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["learn lead", landsOnLead, "onlyfans", "It lands on OnlyFans as "],
    ["learn lead", landsOnLead, "privacy", "It lands on privacy.com.br as "],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
