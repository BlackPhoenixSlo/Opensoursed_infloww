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
import { AutomatedEditor, type WiredTrigger } from "./AutomatedMessagesTab";
import { SM_TRIGGERS } from "./smartMessagesControls";

const get = relay.get as unknown as Mock;
const A = { id: "acc-1", nickname: "Model A", has_session: true, is_active: true };
const B = { id: "acc-2", nickname: "Model B", has_session: true, is_active: true };
const [NUDGE, WELCOME, PURCHASED, , EXPIRED] = SM_TRIGGERS.map((t) => t.label as WiredTrigger);
const EXTRAS = { media_ids: [], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0 };
const q = (p: string, k: string) => new URLSearchParams(p.split("?")[1] ?? "").get(k) ?? "";
let rules: object[] = [];

beforeEach(() => {
  rules = [];
  get.mockReset();
  get.mockImplementation((path: string) => {
    const p = String(path);
    if (p.startsWith("/admin/accounts")) return Promise.resolve({ accounts: [A, B], active_account_id: A.id });
    if (p.startsWith("/admin/automation-rules")) return Promise.resolve({ rules });
    if (p.startsWith("/admin/account-config")) {
      const id = q(p, "account_id");
      return Promise.resolve({ account_id: id, config: { cotag_username: id === A.id ? "collab" : "" } });
    }
    if (p.startsWith("/admin/purchase-followup-config")) {
      const defaults = { enabled: false, text: "", ...EXTRAS, frequency: "every", delay_range: [1, 3] };
      return Promise.resolve({ account_id: q(p, "account_id"), defaults, config: defaults });
    }
    if (p.startsWith("/admin/lifecycle-message-config/buyers")) return Promise.resolve({ window_days: 7, buyers: [] });
    if (p.startsWith("/admin/lifecycle-message-config")) {
      const defaults = { enabled: false, text: "", hours: 24, messages: [], ...EXTRAS, frequency: "once" };
      return Promise.resolve({ account_id: q(p, "account_id"), kind: q(p, "kind"), defaults, config: defaults });
    }
    if (p.startsWith("/admin/nudge-config")) {
      return Promise.resolve({ account_id: q(p, "account_id"), config: { enabled: false, slots: {} }, defaults: {} });
    }
    return Promise.resolve({});
  });
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
});

async function open(trigger: WiredTrigger, accountId: string = A.id) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } });
  render(<QueryClientProvider client={client}><AutomatedEditor trigger={trigger} accountId={accountId} onClose={() => {}} /></QueryClientProvider>);
  const dialog = screen.getByRole("dialog", { name: "New message" });
  await waitFor(() => expect(client.isFetching()).toBe(0));
  return dialog;
}
const card = (d: HTMLElement, name: string) =>
  within(d).queryByRole("heading", { name, level: 2 })?.closest("section") ?? null;
const found = (d: HTMLElement, name: string) => waitFor(() => {
  const c = card(d, name);
  if (!c) throw new Error(`no ${name} card`);
  return c;
});
const NUDGE_CARDS = [
  "What gets sent", "Timing", "Limits", "Spend", "Preview a nudge", "Message lines & images",
  "Advanced: edit pools as JSON", "Share to models",
];

describe("AutomatedEditor extras: Nudge settings", () => {
  it("every Nudge settings group is a collapsible card; collapsing one hides its fields", async () => {
    const d = await open(NUDGE);
    await waitFor(() => expect(within(d).getByRole("button", { name: "Timing" })).toBeTruthy());
    for (const name of NUDGE_CARDS) {
      expect(within(d).getByRole("button", { name }).getAttribute("aria-expanded")).not.toBeNull();
    }
    expect(within(d).getByRole("button", { name: "Advanced: edit pools as JSON" }).getAttribute("aria-expanded")).toBe("false");
    expect(within(d).getByText("Delay (min)")).toBeVisible();
    await act(async () => { fireEvent.click(within(d).getByRole("button", { name: "Timing" })); });
    expect(within(d).getByText("Delay (min)")).not.toBeVisible();
    expect(within(d).getByText("Quiet hours")).toBeVisible();
  });

  it("Run now, Preview and Share stay reachable; no Buyers or co-tag rows on Nudge", async () => {
    rules = [{ id: 5, account_id: A.id, kind: "nudge_online", name: "Nudge online", is_enabled: false, every_seconds: 60, payload: {} }];
    const d = await open(NUDGE);
    await waitFor(() => expect(screen.getByRole("button", { name: "Run now" })).toBeTruthy());
    expect(within(d).getByRole("button", { name: "Preview" })).toBeTruthy();
    expect(within(d).getByRole("button", { name: /^Share to \d+ model/ })).toBeTruthy();
    expect(card(d, "Buyers")).toBeNull();
    expect(card(d, "Tag other Creator(s)")).toBeNull();
  });
});

describe("AutomatedEditor extras: Buyers and Tag other Creator(s)", () => {
  it("lifecycle: Buyers is its own collapsible card, outside the Message card", async () => {
    const d = await open(EXPIRED);
    const buyers = await found(d, "Buyers");
    expect(within(buyers).getByRole("button", { name: "Buyers" }).getAttribute("aria-expanded")).toBe("true");
    expect(card(d, "Message")!.contains(buyers)).toBe(false);
    expect(within(buyers).getByText("No buyers yet.")).toBeTruthy();
  });

  it.each([WELCOME, PURCHASED])("%s has no Buyers card", async (trigger) => {
    const d = await open(trigger);
    await waitFor(() => expect(card(d, "Tag other Creator(s)")).not.toBeNull());
    expect(card(d, "Buyers")).toBeNull();
  });

  it.each([WELCOME, PURCHASED, EXPIRED])("%s shows the Creator's auto co-tag with a link to its settings", async (trigger) => {
    const d = await open(trigger);
    const row = await found(d, "Tag other Creator(s)");
    await waitFor(() => expect(within(row).getByText("@collab")).toBeTruthy());
    expect(within(row).getByRole("link").getAttribute("href")).toBe("/settings/cotag");
    expect(card(d, "Message")!.contains(row)).toBe(false);
  });

  it("a Creator without a co-tag shows Off", async () => {
    const d = await open(PURCHASED, B.id);
    const row = await found(d, "Tag other Creator(s)");
    await waitFor(() => expect(within(row).getByText("Off")).toBeTruthy());
  });
});
