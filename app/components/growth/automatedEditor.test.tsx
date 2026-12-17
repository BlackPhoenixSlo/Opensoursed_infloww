import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});
vi.mock("@/contexts/UserContext", () => ({
  useUser: () => ({ user: { user_id: 1 } }),
  useOptionalUser: () => ({ user: { user_id: 1 } }),
}));
vi.mock("@/contexts/ChatterContext", () => ({
  useChatter: () => ({ chatter: null }),
  useOptionalChatter: () => ({ chatter: null }),
}));

import { relay } from "@/lib/relay";
import { nudgeDraftKey } from "@/hooks/useNudgeConfig";
import { readDraft } from "@/lib/pendingDraft";
import { AutomatedEditor, RANDOM_PICK_HINT, TRIGGER_TEXT, type WiredTrigger } from "./AutomatedMessagesTab";
import { SM_TRIGGERS } from "./smartMessagesControls";

const get = relay.get as unknown as Mock;
const put = relay.put as unknown as Mock;
const A = { id: "acc-1", nickname: "Model A", has_session: true, is_active: true };
const B = { id: "acc-2", nickname: "Model B", has_session: true, is_active: true };
const WIRED = [
  "Fan comes online", "Fan subscribes for the first time", "Fan purchases PPV", "Fan's subscription near expiry",
  "Fan's subscription expired", "Fan resubscribes after a break", "Fan's birthday",
];
const PURCHASED = SM_TRIGGERS[2].label as WiredTrigger;
const EXPIRED = SM_TRIGGERS[4].label as WiredTrigger;
const NUDGE = SM_TRIGGERS[0].label as WiredTrigger;
const EXTRAS = { media_ids: [], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0 };
const q = (p: string, k: string) => new URLSearchParams(p.split("?")[1] ?? "").get(k) ?? "";

beforeEach(() => {
  get.mockReset();
  put.mockReset();
  get.mockImplementation((path: string) => {
    const p = String(path);
    if (p.startsWith("/admin/accounts")) return Promise.resolve({ accounts: [A, B], active_account_id: A.id });
    if (p.startsWith("/admin/automation-rules")) return Promise.resolve({ rules: [] });
    if (p.startsWith("/admin/purchase-followup-config")) {
      const defaults = { enabled: false, text: "", ...EXTRAS, frequency: "every", delay_range: [1, 3] };
      return Promise.resolve({ account_id: q(p, "account_id"), defaults, config: { ...defaults, text: `Thanks from ${q(p, "account_id")}` } });
    }
    if (p.startsWith("/admin/lifecycle-message-config/buyers")) return Promise.resolve({ window_days: 7, buyers: [] });
    if (p.startsWith("/admin/lifecycle-message-config")) {
      const defaults = { enabled: false, text: "", hours: 24, messages: [], ...EXTRAS, frequency: "once" };
      return Promise.resolve({ account_id: q(p, "account_id"), kind: q(p, "kind"), defaults, config: defaults });
    }
    if (p.startsWith("/admin/nudge-config")) {
      return Promise.resolve({ account_id: q(p, "account_id"), config: { enabled: true, slots: {} }, defaults: {} });
    }
    return Promise.resolve({});
  });
  put.mockImplementation((_p: string, body: { account_id: string; config: unknown }) => Promise.resolve(body));
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
});

let onClose: Mock;
async function open(trigger: WiredTrigger, accountId: string | null = A.id) {
  onClose = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } });
  render(<QueryClientProvider client={client}><AutomatedEditor trigger={trigger} accountId={accountId} onClose={onClose} /></QueryClientProvider>);
  const dialog = screen.getByRole("dialog", { name: "New message" });
  await waitFor(() => expect(client.isFetching()).toBe(0));
  return dialog;
}
const triggerBox = (d: HTMLElement) => within(d).getByRole("combobox", { name: "Trigger" });
async function choose(box: HTMLElement, name: string | RegExp) {
  await act(async () => { fireEvent.click(box); });
  await act(async () => { fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name })); });
}
const escape = () => act(async () => { fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" }); });
const message = (d: HTMLElement) => within(d).getByLabelText("Message") as HTMLTextAreaElement;

describe("AutomatedEditor: the New message popup", () => {
  it("has Back / Save, Send to on the current Creator, Rules with every wired trigger and the random-pick hint", async () => {
    const d = await open(PURCHASED);
    expect(within(d).getByRole("button", { name: "Back" })).toBeTruthy();
    expect(within(d).queryByRole("button", { name: "Close" })).toBeNull();
    expect(within(d).getAllByRole("button", { name: "Save" })).toHaveLength(1);
    expect(within(d).getByRole("combobox", { name: "Creator" }).textContent).toContain(A.nickname);
    expect(triggerBox(d).textContent).toBe(TRIGGER_TEXT[PURCHASED]);
    fireEvent.click(triggerBox(d));
    expect(within(screen.getByRole("listbox")).getAllByRole("option").map((o) => o.textContent)).toEqual(WIRED);
    fireEvent.click(triggerBox(d));
    expect(within(d).getByText(RANDOM_PICK_HINT)).toBeTruthy();
    expect(message(d).value).toBe(`Thanks from ${A.id}`);
  });

  it("switching trigger in place loads that trigger's config", async () => {
    const d = await open(PURCHASED);
    const confirm = vi.spyOn(window, "confirm");
    await choose(triggerBox(d), TRIGGER_TEXT[EXPIRED]);
    expect(confirm).not.toHaveBeenCalled();
    expect(await within(d).findByRole("heading", { name: "Expired", level: 3 })).toBeTruthy();
    expect(get.mock.calls.map(([p]) => String(p))).toContain(`/admin/lifecycle-message-config?account_id=${A.id}&kind=expired_message`);
  });

  it("a dirty switch asks: no keeps the draft, yes loads the other Creator", async () => {
    const d = await open(PURCHASED);
    fireEvent.change(message(d), { target: { value: "typed" } });
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    await choose(triggerBox(d), TRIGGER_TEXT[EXPIRED]);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(message(d).value).toBe("typed");
    expect(triggerBox(d).textContent).toBe(TRIGGER_TEXT[PURCHASED]);
    await escape();
    expect(onClose).not.toHaveBeenCalled();
    await choose(within(d).getByRole("combobox", { name: "Creator" }), new RegExp(B.nickname));
    expect(confirm).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(message(d).value).toBe(`Thanks from ${B.id}`));
    await escape();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("header Save sends the trigger's own save request, then the draft is clean and Escape closes", async () => {
    const d = await open(PURCHASED);
    fireEvent.change(message(d), { target: { value: "Thanks, {name}" } });
    await escape();
    expect(onClose).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    const [path, body, ctx] = put.mock.calls[0];
    expect(path).toBe("/admin/purchase-followup-config");
    expect(ctx).toEqual({ cellAccountId: A.id });
    expect(body).toMatchObject({ account_id: A.id, config: { enabled: false, text: "Thanks, {name}" } });
    await escape();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Nudge takes its Creator from Send to, with no Account select of its own", async () => {
    const d = await open(NUDGE);
    expect(within(d).getByRole("heading", { name: "Nudge online" })).toBeTruthy();
    expect(within(d).queryByText("Account")).toBeNull();
    await choose(within(d).getByRole("combobox", { name: "Creator" }), new RegExp(B.nickname));
    await waitFor(() => expect(get.mock.calls.map(([p]) => String(p))).toContain(`/admin/nudge-config?account_id=${B.id}`));
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/nudge-config", expect.objectContaining({ account_id: B.id }), expect.anything()));
  });

  it("a double-clicked header Save sends one request and stays disabled while it runs", async () => {
    let land: (v: unknown) => void = () => {};
    put.mockImplementation((_p: string, body: unknown) => new Promise((r) => { land = () => r(body); }));
    const d = await open(PURCHASED);
    fireEvent.change(message(d), { target: { value: "once" } });
    const saveBtn = within(d).getByRole("button", { name: "Save" });
    await act(async () => { fireEvent.click(saveBtn); fireEvent.click(saveBtn); });
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Saving…" })); });
    expect(within(d).getByRole("button", { name: "Saving…" })).toBeDisabled();
    expect(put).toHaveBeenCalledTimes(1);
    await act(async () => { land(undefined); });
    await waitFor(() => expect(within(d).getByText("Saved")).toBeTruthy());
    expect(put).toHaveBeenCalledTimes(1);
  });

  it("opened before accounts load, Send to fills the first Creator and Nudge loads it", async () => {
    const d = await open(NUDGE, null);
    await waitFor(() => expect(within(d).getByRole("combobox", { name: "Creator" }).textContent).toContain(A.nickname));
    await waitFor(() => expect(get.mock.calls.map(([p]) => String(p))).toContain(`/admin/nudge-config?account_id=${A.id}`));
  });

  it("editing Nudge after a save hides Saved and makes Escape ask again", async () => {
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Save" })); });
    await waitFor(() => expect(within(d).getByText("Saved")).toBeTruthy());
    await act(async () => { fireEvent.click(within(d).getByRole("switch", { name: "Enabled" })); });
    expect(within(d).queryByText("Saved")).toBeNull();
    await escape();
    expect(onClose).not.toHaveBeenCalled();
  });
  it("Back on a dirty draft asks: no keeps it open, yes closes", async () => {
    const d = await open(PURCHASED);
    fireEvent.change(message(d), { target: { value: "typed" } });
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Back" })); });
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
    expect(message(d).value).toBe("typed");
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Back" })); });
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Back on a clean draft closes without asking", async () => {
    const d = await open(PURCHASED);
    const confirm = vi.spyOn(window, "confirm");
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Back" })); });
    expect(confirm).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Trigger and Creator are locked while a Save runs, then switch again", async () => {
    let land: (v: unknown) => void = () => {};
    put.mockImplementation((_p: string, body: unknown) => new Promise((r) => { land = () => r(body); }));
    const d = await open(PURCHASED);
    fireEvent.change(message(d), { target: { value: "once" } });
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Save" })); });
    expect(triggerBox(d)).toBeDisabled();
    expect(within(d).getByRole("combobox", { name: "Creator" })).toBeDisabled();
    await act(async () => { land(undefined); });
    await waitFor(() => expect(triggerBox(d)).not.toBeDisabled());
    await choose(triggerBox(d), TRIGGER_TEXT[EXPIRED]);
    expect(await within(d).findByRole("heading", { name: "Expired", level: 3 })).toBeTruthy();
  });

  it("typed but unapplied Nudge JSON makes Escape hold", async () => {
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Advanced: edit pools as JSON" })); });
    const json = d.querySelector("textarea.font-mono") as HTMLTextAreaElement;
    await act(async () => { fireEvent.change(json, { target: { value: '{"default": {}}' } }); });
    await escape();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("a discarded Nudge draft stays gone: switching back loads the saved config", async () => {
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("switch", { name: "Enabled" })); });
    await waitFor(() => expect(readDraft(nudgeDraftKey(A.id))).not.toBeNull());
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await choose(within(d).getByRole("combobox", { name: "Creator" }), new RegExp(B.nickname));
    await waitFor(() => expect(get.mock.calls.map(([p]) => String(p))).toContain(`/admin/nudge-config?account_id=${B.id}`));
    expect(readDraft(nudgeDraftKey(A.id))).toBeNull();
    await choose(within(d).getByRole("combobox", { name: "Creator" }), new RegExp(A.nickname));
    await waitFor(() => expect(within(d).getByRole("switch", { name: "Enabled" })).toBeChecked());
    expect(readDraft(nudgeDraftKey(A.id))).toBeNull();
  });

  it("Back discarding a dirty Nudge draft clears it", async () => {
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("switch", { name: "Enabled" })); });
    await waitFor(() => expect(readDraft(nudgeDraftKey(A.id))).not.toBeNull());
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Back" })); });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(readDraft(nudgeDraftKey(A.id))).toBeNull();
  });
});
