import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});
const session = vi.hoisted(() => ({
  user: { user_id: 1 } as null | { user_id: number }, chatter: null as null | { id: number },
}));
vi.mock("@/contexts/UserContext", () => ({
  useUser: () => ({ user: session.user }),
  useOptionalUser: () => ({ user: session.user }),
}));
vi.mock("@/contexts/ChatterContext", () => ({
  useChatter: () => ({ chatter: session.chatter }),
  useOptionalChatter: () => ({ chatter: session.chatter }),
}));

import { relay } from "@/lib/relay";
import { nudgeDraftKey } from "@/hooks/useNudgeConfig";
import { readDraft } from "@/lib/pendingDraft";
import { AutomatedEditor, RANDOM_PICK_HINT, TRIGGER_TEXT, type WiredTrigger } from "./AutomatedMessagesTab";
import { SM_TRIGGERS } from "./smartMessagesControls";

const get = relay.get as unknown as Mock;
const put = relay.put as unknown as Mock;
const post = relay.post as unknown as Mock;
const patch = relay.patch as unknown as Mock;
const A = { id: "acc-1", nickname: "Model A", has_session: true, is_active: true };
const B = { id: "acc-2", nickname: "Model B", has_session: true, is_active: true };
const WIRED = [
  "Fan comes online", "Fan subscribes for the first time", "Fan purchases PPV", "Fan's subscription near expiry",
  "Fan's subscription expired", "Fan resubscribes after a break", "Fan's birthday",
];
const PURCHASED = SM_TRIGGERS[2].label as WiredTrigger;
const EXPIRED = SM_TRIGGERS[4].label as WiredTrigger;
const NUDGE = SM_TRIGGERS[0].label as WiredTrigger;
const WELCOME = SM_TRIGGERS[1].label as WiredTrigger;
const EXTRAS = { media_ids: [], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0 };
const q = (p: string, k: string) => new URLSearchParams(p.split("?")[1] ?? "").get(k) ?? "";

beforeEach(() => {
  get.mockReset();
  put.mockReset();
  post.mockReset();
  patch.mockReset();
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
  session.chatter = null;
  session.user = { user_id: 1 };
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
    expect(within(d).getAllByRole("button", { name: "Save draft" })).toHaveLength(1);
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

  it("lifecycle: the hours sit in Rules; Media & price sits in the Message card, outside the collection pane", async () => {
    const d = await open(EXPIRED);
    const card = (name: string) => within(d).getByRole("heading", { name, level: 2 }).closest("section") as HTMLElement;
    expect(within(card("Rules")).getByLabelText("Fan’s subscription expired")).toBeTruthy();
    const media = within(card("Message")).getByRole("region", { name: "Media & price" });
    expect(within(d).getByRole("region", { name: "Collection1" }).contains(media)).toBe(false);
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
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Save draft" })); });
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
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save draft" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Save draft" })); });
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/nudge-config", expect.objectContaining({ account_id: B.id }), expect.anything()));
  });

  it("a double-clicked header Save sends one request and stays disabled while it runs", async () => {
    let land: (v: unknown) => void = () => {};
    put.mockImplementation((_p: string, body: unknown) => new Promise((r) => { land = () => r(body); }));
    const d = await open(PURCHASED);
    fireEvent.change(message(d), { target: { value: "once" } });
    const saveBtn = within(d).getByRole("button", { name: "Save draft" });
    await act(async () => { fireEvent.click(saveBtn); fireEvent.click(saveBtn); });
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Saving…" })); });
    expect(within(d).getByRole("button", { name: "Saving…" })).toBeDisabled();
    expect(put).toHaveBeenCalledTimes(1);
    await act(async () => { land(undefined); });
    await waitFor(() => expect(within(d).getByText(/^Saved at:/)).toBeTruthy());
    expect(put).toHaveBeenCalledTimes(1);
  });

  it("opened before accounts load, Send to fills the first Creator and Nudge loads it", async () => {
    const d = await open(NUDGE, null);
    await waitFor(() => expect(within(d).getByRole("combobox", { name: "Creator" }).textContent).toContain(A.nickname));
    await waitFor(() => expect(get.mock.calls.map(([p]) => String(p))).toContain(`/admin/nudge-config?account_id=${A.id}`));
  });

  it("opened before accounts load, re-picking the shown Creator is not a switch: no prompt, edits and draft kept", async () => {
    const d = await open(NUDGE, null);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save draft" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("switch", { name: "Attach image" })); });
    await waitFor(() => expect(readDraft(nudgeDraftKey(A.id))).not.toBeNull());
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    await choose(within(d).getByRole("combobox", { name: "Creator" }), new RegExp(A.nickname));
    expect(confirm).not.toHaveBeenCalled();
    expect(within(d).getByRole("switch", { name: "Attach image" })).not.toBeChecked();
    expect(readDraft(nudgeDraftKey(A.id))).not.toBeNull();
    confirm.mockReturnValue(false);
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Back" })); });
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("editing Nudge after a save hides Saved and makes Escape ask again", async () => {
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save draft" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Save draft" })); });
    await waitFor(() => expect(within(d).getByText(/^Saved at:/)).toBeTruthy());
    await act(async () => { fireEvent.click(within(d).getByRole("switch", { name: "Attach image" })); });
    expect(within(d).queryByText(/^Saved at:/)).toBeNull();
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
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Save draft" })); });
    expect(triggerBox(d)).toBeDisabled();
    expect(within(d).getByRole("combobox", { name: "Creator" })).toBeDisabled();
    await act(async () => { land(undefined); });
    await waitFor(() => expect(triggerBox(d)).not.toBeDisabled());
    await choose(triggerBox(d), TRIGGER_TEXT[EXPIRED]);
    expect(await within(d).findByRole("heading", { name: "Expired", level: 3 })).toBeTruthy();
  });

  it("typed but unapplied Nudge JSON makes Escape hold", async () => {
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save draft" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Advanced: edit pools as JSON" })); });
    const json = d.querySelector("textarea.font-mono") as HTMLTextAreaElement;
    await act(async () => { fireEvent.change(json, { target: { value: '{"default": {}}' } }); });
    await escape();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("a discarded Nudge draft stays gone: switching back loads the saved config", async () => {
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save draft" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("switch", { name: "Attach image" })); });
    await waitFor(() => expect(readDraft(nudgeDraftKey(A.id))).not.toBeNull());
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await choose(within(d).getByRole("combobox", { name: "Creator" }), new RegExp(B.nickname));
    await waitFor(() => expect(get.mock.calls.map(([p]) => String(p))).toContain(`/admin/nudge-config?account_id=${B.id}`));
    expect(readDraft(nudgeDraftKey(A.id))).toBeNull();
    await choose(within(d).getByRole("combobox", { name: "Creator" }), new RegExp(A.nickname));
    await waitFor(() => expect(within(d).getByRole("switch", { name: "Attach image" })).toBeChecked());
    expect(readDraft(nudgeDraftKey(A.id))).toBeNull();
  });

  it("Back discarding a dirty Nudge draft clears it", async () => {
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Save draft" })).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("switch", { name: "Attach image" })); });
    await waitFor(() => expect(readDraft(nudgeDraftKey(A.id))).not.toBeNull());
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Back" })); });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(readDraft(nudgeDraftKey(A.id))).toBeNull();
  });
});

const btn = (d: HTMLElement, name: string) => within(d).getByRole("button", { name });
const serveRules = (rules: object[]) => {
  const base = get.getMockImplementation()!;
  get.mockImplementation((path: string) => (String(path).startsWith("/admin/automation-rules")
    ? Promise.resolve({ rules }) : base(path)));
};
const lastPut = () => put.mock.calls[put.mock.calls.length - 1];

describe("AutomatedEditor: Publish turns it on, Save keeps its state, one Turn off", () => {
  it("off: Save draft keeps it off; Publish sends it on and the header flips to Active + Save changes; Turn off flips back", async () => {
    const d = await open(PURCHASED);
    expect(within(d).queryByText("Active")).toBeNull();
    expect(within(d).queryByRole("button", { name: "Turn off" })).toBeNull();
    expect(within(d).queryByRole("switch", { name: "On" })).toBeNull();
    await act(async () => { fireEvent.click(btn(d, "Save draft")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(lastPut()[1]).toMatchObject({ config: { enabled: false } });
    await act(async () => { fireEvent.click(btn(d, "Publish")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(lastPut()[1]).toMatchObject({ config: { enabled: true, text: `Thanks from ${A.id}` } });
    await waitFor(() => expect(within(d).getByText("Active")).toBeTruthy());
    expect(within(d).queryByRole("button", { name: "Publish" })).toBeNull();
    await act(async () => { fireEvent.click(btn(d, "Save changes")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(3));
    expect(lastPut()[1]).toMatchObject({ config: { enabled: true } });
    await act(async () => { fireEvent.click(btn(d, "Turn off")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(4));
    expect(lastPut()[1]).toMatchObject({ config: { enabled: false } });
    await waitFor(() => expect(btn(d, "Publish")).toBeTruthy());
    expect(within(d).queryByText("Active")).toBeNull();
    expect(btn(d, "Save draft")).toBeTruthy();
  });

  it("a text-less draft can be saved but not published", async () => {
    const d = await open(PURCHASED);
    fireEvent.change(message(d), { target: { value: "  " } });
    expect(btn(d, "Save draft")).not.toBeDisabled();
    expect(btn(d, "Publish")).toBeDisabled();
    expect(within(d).getByText("Write a message to turn this on.")).toBeTruthy();
  });

  it("everything is disabled while a Publish runs", async () => {
    let land: (v: unknown) => void = () => {};
    put.mockImplementation((_p: string, body: unknown) => new Promise((r) => { land = () => r(body); }));
    const d = await open(PURCHASED);
    await act(async () => { fireEvent.click(btn(d, "Publish")); });
    expect(btn(d, "Publishing…")).toBeDisabled();
    expect(btn(d, "Save draft")).toBeDisabled();
    await act(async () => { land(undefined); });
    await waitFor(() => expect(btn(d, "Turn off")).not.toBeDisabled());
  });

  it("a chatter cannot publish: Publish is disabled with the owner refusal", async () => {
    session.user = null;
    session.chatter = { id: 9 };
    const d = await open(PURCHASED);
    expect(btn(d, "Publish")).toBeDisabled();
    expect(btn(d, "Publish").getAttribute("title")).toBe("Only the owner can turn it on.");
    expect(within(d).getByText("Only the owner can turn it on.")).toBeTruthy();
    expect(btn(d, "Save draft")).not.toBeDisabled();
  });

  it("an owner who also has a chatter session can publish (the user session wins, as on the server)", async () => {
    session.chatter = { id: 9 };
    const d = await open(PURCHASED);
    await waitFor(() => expect(btn(d, "Publish")).not.toBeDisabled());
    expect(within(d).queryByText("Only the owner can turn it on.")).toBeNull();
  });

  it("refused lifecycle: Publish disabled with the refusal; stored on, Turn off still writes it off", async () => {
    const base = get.getMockImplementation()!;
    let on = false;
    get.mockImplementation((path: string) => {
      const p = String(path);
      if (p.startsWith("/admin/lifecycle-message-config") && !p.includes("buyers")) {
        const c = { enabled: on, text: "hi", hours: 24, messages: [], ...EXTRAS, frequency: "once" };
        return Promise.resolve({ account_id: A.id, kind: "expired_message", defaults: c, config: c, refusal: "platform_lacks:renewal_state" });
      }
      return base(path);
    });
    let d = await open(EXPIRED);
    expect(btn(d, "Publish")).toBeDisabled();
    expect(btn(d, "Publish").getAttribute("title")).toMatch(/not on this platform/);
    cleanup();
    on = true;
    d = await open(EXPIRED);
    expect(within(d).getByText("Active")).toBeTruthy();
    expect(btn(d, "Save changes")).toBeDisabled();
    await act(async () => { fireEvent.click(btn(d, "Turn off")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(lastPut()[1]).toMatchObject({ kind: "expired_message", config: { enabled: false } });
    await waitFor(() => expect(btn(d, "Publish")).toBeTruthy());
  });

  it("Nudge: no Enabled switch; Save draft writes it off, Publish stays pending until the rules refetch lands, then shows Active", async () => {
    const d = await open(NUDGE);
    expect(within(d).queryByRole("switch", { name: "Enabled" })).toBeNull();
    await waitFor(() => expect(btn(d, "Save draft")).not.toBeDisabled());
    await act(async () => { fireEvent.click(btn(d, "Save draft")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(lastPut()[1]).toMatchObject({ account_id: A.id, config: { enabled: false } });
    const base = get.getMockImplementation()!;
    let releaseRules: () => void = () => {};
    const armed = { id: 5, account_id: A.id, kind: "nudge_online", name: "Nudge online", is_enabled: true, every_seconds: 60, payload: {} };
    get.mockImplementation((path: string) => (String(path).startsWith("/admin/automation-rules")
      ? new Promise((r) => { releaseRules = () => r({ rules: [armed] }); }) : base(path)));
    await act(async () => { fireEvent.click(btn(d, "Publish")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(lastPut()[1]).toMatchObject({ config: { enabled: true } });
    await act(async () => { await Promise.resolve(); });
    expect(btn(d, "Publishing…")).toBeDisabled();
    expect(within(d).queryByRole("button", { name: "Save draft" })).toBeDisabled();
    await act(async () => { releaseRules(); });
    await waitFor(() => expect(within(d).getByText("Active")).toBeTruthy());
    expect(within(d).queryByRole("button", { name: "Publish" })).toBeNull();
    await act(async () => { fireEvent.click(btn(d, "Save changes")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(3));
    expect(lastPut()[1]).toMatchObject({ config: { enabled: true } });
  });

  it("Delayed welcome: Publish creates it on and flips to Active; Turn off parks it; Publish turns it back on", async () => {
    let rules: Record<string, unknown>[] = [];
    const base = get.getMockImplementation()!;
    get.mockImplementation((path: string) => (String(path).startsWith("/admin/automation-rules")
      ? Promise.resolve({ rules }) : base(path)));
    post.mockImplementation((_p: string, body: Record<string, unknown>) => {
      const rule = { id: 7, trigger: {}, quiet_hours: null, created_at: null, last_run: null, next_due_at: null,
        has_pending_job: false, payload: {}, ...body };
      rules = [rule];
      return Promise.resolve(rule);
    });
    patch.mockImplementation((_p: string, body: Record<string, unknown>) => {
      rules = [{ ...rules[0], ...body }];
      return Promise.resolve(rules[0]);
    });
    const d = await open(WELCOME);
    expect(within(d).queryByRole("switch", { name: "Enabled" })).toBeNull();
    expect(within(d).queryByText("Active")).toBeNull();
    await waitFor(() => expect(btn(d, "Publish")).not.toBeDisabled());
    await act(async () => { fireEvent.click(btn(d, "Publish")); });
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1]).toMatchObject({ kind: "send_welcome", is_enabled: true });
    await waitFor(() => expect(within(d).getByText("Active")).toBeTruthy());
    await act(async () => { fireEvent.click(btn(d, "Turn off")); });
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(patch.mock.calls[0][1]).toMatchObject({ is_enabled: false });
    await waitFor(() => expect(btn(d, "Publish")).toBeTruthy());
    expect(within(d).queryByText("Active")).toBeNull();
    await act(async () => { fireEvent.click(btn(d, "Publish")); });
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
    expect(patch.mock.calls[1][1]).toMatchObject({ is_enabled: true });
    await waitFor(() => expect(within(d).getByText("Active")).toBeTruthy());
  });

  it("Nudge on (its rule ticking): Active, Save changes keeps it on, Turn off writes it off", async () => {
    serveRules([{ id: 5, account_id: A.id, kind: "nudge_online", name: "Nudge online", is_enabled: true, every_seconds: 60, payload: {} }]);
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByText("Active")).toBeTruthy());
    await waitFor(() => expect(btn(d, "Save changes")).not.toBeDisabled());
    await act(async () => { fireEvent.click(btn(d, "Save changes")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(lastPut()[1]).toMatchObject({ config: { enabled: true } });
    await act(async () => { fireEvent.click(btn(d, "Turn off")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(lastPut()[1]).toMatchObject({ config: { enabled: false } });
  });

  it("Nudge Turn off with unsaved edits writes the stored config off; the edits stay a dirty draft", async () => {
    serveRules([{ id: 5, account_id: A.id, kind: "nudge_online", name: "Nudge online", is_enabled: true, every_seconds: 60, payload: {} }]);
    const d = await open(NUDGE);
    await waitFor(() => expect(btn(d, "Turn off")).not.toBeDisabled());
    await act(async () => { fireEvent.click(within(d).getByRole("switch", { name: "Attach image" })); });
    await act(async () => { fireEvent.click(btn(d, "Turn off")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(lastPut()[1]).toEqual({ account_id: A.id, config: { enabled: false, slots: {} } });
    expect(within(d).getByRole("switch", { name: "Attach image" })).not.toBeChecked();
    expect(within(d).queryByText("Saved.")).toBeNull();
    await waitFor(() => expect(readDraft<{ nudge_line_image?: boolean }>(nudgeDraftKey(A.id))?.draft.nudge_line_image).toBe(false));
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await act(async () => { fireEvent.click(btn(d, "Back")); });
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("AutomatedEditor: on/off comes from the write, not a stale draft", () => {
  const purchaseOn = () => {
    const base = get.getMockImplementation()!;
    get.mockImplementation((path: string) => {
      if (!String(path).startsWith("/admin/purchase-followup-config")) return base(path);
      const defaults = { enabled: false, text: "", ...EXTRAS, frequency: "every", delay_range: [1, 3] };
      return Promise.resolve({ account_id: A.id, defaults, config: { ...defaults, enabled: true, text: "hi" } });
    });
  };
  const welcomeOn = (payload: Record<string, unknown> = {}) => {
    let rules: Record<string, unknown>[] = [{ id: 7, account_id: A.id, kind: "send_welcome", name: "Welcome", is_enabled: true,
      every_seconds: 300, trigger: {}, quiet_hours: null, created_at: null, last_run: null, next_due_at: null,
      has_pending_job: false, payload }];
    const base = get.getMockImplementation()!;
    get.mockImplementation((path: string) => (String(path).startsWith("/admin/automation-rules")
      ? Promise.resolve({ rules }) : base(path)));
    let land = () => {};
    patch.mockImplementation((_p: string, body: Record<string, unknown>) => new Promise((r) => {
      land = () => { rules = [{ ...rules[0], ...body }]; r(rules[0]); };
    }));
    return () => land();
  };

  it("Delayed welcome: an edit typed during Turn off / Publish keeps the written state; the next Save keeps it", async () => {
    const land = welcomeOn();
    const d = await open(WELCOME);
    await waitFor(() => expect(within(d).getByText("Active")).toBeTruthy());
    const every = within(d).getByRole("spinbutton");
    await act(async () => { fireEvent.click(btn(d, "Turn off")); });
    await act(async () => { fireEvent.change(every, { target: { value: "15" } }); });
    await act(async () => { land(); });
    await waitFor(() => expect(btn(d, "Publish")).toBeTruthy());
    expect(within(d).queryByText("Active")).toBeNull();
    await act(async () => { fireEvent.click(btn(d, "Publish")); });
    await act(async () => { fireEvent.change(every, { target: { value: "20" } }); });
    await act(async () => { land(); });
    await waitFor(() => expect(within(d).getByText("Active")).toBeTruthy());
    await act(async () => { fireEvent.click(btn(d, "Save changes")); });
    await act(async () => { land(); });
    expect(patch.mock.calls[patch.mock.calls.length - 1][1]).toMatchObject({ is_enabled: true, every_seconds: 1200 });
  });

  it.each([[PURCHASED, "/admin/purchase-followup-config"], [EXPIRED, "/admin/lifecycle-message-config?"]])(
    "%s: the write stays pending until its config refetch lands", async (trigger, prefix) => {
      const d = await open(trigger as WiredTrigger);
      const base = get.getMockImplementation()!;
      let release = () => {};
      get.mockImplementation((path: string) => (String(path).startsWith(prefix)
        ? new Promise((r) => { release = () => r(base(path)); }) : base(path)));
      await act(async () => { fireEvent.click(btn(d, "Save draft")); });
      await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
      await act(async () => { await Promise.resolve(); });
      expect(btn(d, "Saving…")).toBeDisabled();
      await act(async () => { release(); });
      await waitFor(() => expect(btn(d, "Save draft")).not.toBeDisabled());
    });

  it("a chatter on an active rule: Save changes is disabled with the owner refusal; Turn off still works", async () => {
    session.user = null;
    session.chatter = { id: 9 };
    purchaseOn();
    const d = await open(PURCHASED);
    expect(within(d).getByText("Active")).toBeTruthy();
    expect(btn(d, "Save changes")).toBeDisabled();
    expect(btn(d, "Save changes").getAttribute("title")).toBe("Only the owner can turn it on.");
    expect(btn(d, "Turn off")).not.toBeDisabled();
  });

  it("an invalid draft does not block Turn off: it writes only enabled:false and keeps the edit", async () => {
    purchaseOn();
    const d = await open(PURCHASED);
    fireEvent.change(message(d), { target: { value: "  " } });
    expect(btn(d, "Save changes")).toBeDisabled();
    await act(async () => { fireEvent.click(btn(d, "Turn off")); });
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(lastPut()[1]).toEqual({ account_id: A.id, config: { enabled: false } });
    await waitFor(() => expect(btn(d, "Publish")).toBeTruthy());
    expect(message(d).value).toBe("  ");
  });

  it("Delayed welcome: an invalid follow-up does not block Turn off: it PATCHes only is_enabled:false", async () => {
    const land = welcomeOn({ message: "hi", follow_ups: [{ text: "later", delay_minutes: null }] });
    const d = await open(WELCOME);
    await waitFor(() => expect(within(d).getByText("Active")).toBeTruthy());
    expect(btn(d, "Save changes")).toBeDisabled();
    await act(async () => { fireEvent.click(btn(d, "Turn off")); });
    await act(async () => { land(); });
    expect(patch.mock.calls[0][1]).toEqual({ is_enabled: false });
    await waitFor(() => expect(btn(d, "Publish")).toBeTruthy());
  });
});


describe("AutomatedEditor: Auto-unsend in the Message card header", () => {
  const card = (d: HTMLElement) => within(d).getByRole("heading", { name: "Message", level: 2 }).closest("section") as HTMLElement;
  const openUnsend = async (d: HTMLElement) => {
    const header = within(card(d)).getByRole("heading", { name: "Message", level: 2 }).parentElement as HTMLElement;
    await act(async () => { fireEvent.click(within(header).getByRole("button", { name: "Auto-unsend" })); });
    return screen.getByRole("dialog", { name: "Auto unsend settings" });
  };
  const stopBox = (m: HTMLElement) => within(m).queryByRole("checkbox", { name: "Stop message sequence" }) as HTMLInputElement | null;

  it("welcome: Cancel discards; Save lands unsend + stop on reply in the saved rule", async () => {
    post.mockImplementation((_p: string, body: Record<string, unknown>) => Promise.resolve({ id: 7, payload: {}, ...body }));
    const d = await open(WELCOME);
    expect(within(d).queryByLabelText("Unsend after (hours)")).toBeNull();
    let m = await openUnsend(d);
    fireEvent.click(stopBox(m)!);
    await act(async () => { fireEvent.click(within(m).getByRole("button", { name: "Cancel" })); });
    expect(screen.queryByRole("dialog", { name: "Auto unsend settings" })).toBeNull();
    m = await openUnsend(d);
    expect(stopBox(m)!.checked).toBe(true);
    expect(within(m).getByText(/Follow-ups always stop once the fan replies/)).toBeTruthy();
    fireEvent.click(within(m).getByRole("checkbox", { name: "Unsend messages" }));
    expect(within(m).getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.change(within(m).getByLabelText("Unsend after (minutes)"), { target: { value: "30" } });
    fireEvent.click(stopBox(m)!);
    await act(async () => { fireEvent.click(within(m).getByRole("button", { name: "Save" })); });
    expect(screen.queryByRole("dialog", { name: "Auto unsend settings" })).toBeNull();
    await act(async () => { fireEvent.click(btn(d, "Save draft")); });
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1]).toMatchObject({ kind: "send_welcome", payload: { unsend_minutes: 30, stop_on_reply: false } });
  });

  it("lifecycle: Stop message sequence is always on; purchase: no sequence, no row", async () => {
    let m = await openUnsend(await open(EXPIRED));
    expect(stopBox(m)).toMatchObject({ checked: true, disabled: true });
    cleanup();
    m = await openUnsend(await open(PURCHASED));
    expect(stopBox(m)).toBeNull();
    expect(within(m).getByRole("checkbox", { name: "Unsend messages" })).toBeTruthy();
  });
});
