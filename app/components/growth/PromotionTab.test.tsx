import { readAgainTitle, realPromoLead, unconfirmedText } from "@/components/growth/PromotionTab";
import { promoListDetail, promoListHelp } from "@/components/growth/PromoListRow";
import { unreachableText } from "@/components/growth/LinksListFrame";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});

import PromoListRow from "@/components/growth/PromoListRow";
import PromotionTab from "@/components/growth/PromotionTab";
import { relay, RelayError } from "@/lib/relay";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;
const patch = relay.patch as unknown as Mock;
const put = relay.put as unknown as Mock;

const promo = (over: Record<string, unknown>) => ({
  id: null, of_promo_id: null, name: "Promo", discount_percent: null, price_cents: 0, subscribe_counts: 10,
  subscribe_days: 7, message: "", promo_type: "all", status: "active", subscriber_count: 0, auto_reactivate: false,
  reactivate_count: 0, last_reactivated_at: null, keep_lines: [], created_at: null, source: "mirror", ...over,
});
const CAMPAIGNS = [
  promo({ id: 1, of_promo_id: 501, name: "Live week", discount_percent: 100, subscriber_count: 2, auto_reactivate: true,
    created_at: "2026-10-01T10:00:00+00:00", promo_type: "all,expired" }),
  promo({ id: 2, of_promo_id: 502, name: "Old one", status: "finished", subscribe_counts: 0 }),
];

let client: QueryClient;
beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } });
  [get, post, patch, put].forEach((m) => m.mockReset());
  get.mockImplementation((path: string) => {
    if (path.startsWith("/admin/promotions")) return Promise.resolve({ campaigns: CAMPAIGNS, of_available: true });
    if (path === "/api/of/v2/users/me") return Promise.resolve({ subscribePrice: 10, subscriptionBundles: [] });
    return Promise.resolve({});
  });
  post.mockResolvedValue({});
  patch.mockResolvedValue({});
  put.mockResolvedValue({});
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const mount = (ui: React.ReactElement) => render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);

function choose(combobox: HTMLElement, option: string | RegExp) {
  fireEvent.click(combobox);
  fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name: option }));
}
function optionsOf(combobox: HTMLElement) {
  fireEvent.click(combobox);
  const names = within(screen.getByRole("listbox")).getAllByRole("option").map((o) => o.textContent);
  fireEvent.click(combobox);
  return names;
}

describe("PromotionTab before its first data", () => {
  it("draws placeholder rows, never the empty state, while the campaigns read is out", () => {
    get.mockImplementation(() => new Promise(() => {}));
    const { container } = mount(<PromotionTab accountId="a1" />);
    expect(container.querySelector("[data-empty-state]")).toBeNull();
    expect(container.querySelectorAll("table [data-loading]").length).toBeGreaterThan(0);
    expect(within(screen.getByRole("table", { name: "Campaigns" })).queryByText(/Loading/)).toBeNull();
  });
  it("draws placeholder rows while the Creators load (no Creator picked yet), the empty state after", () => {
    const { container, rerender } = mount(<PromotionTab accountId={null} creatorsLoading />);
    expect(container.querySelector("[data-empty-state]")).toBeNull();
    expect(container.querySelectorAll("table [data-loading]").length).toBeGreaterThan(0);
    rerender(<QueryClientProvider client={client}><PromotionTab accountId={null} /></QueryClientProvider>);
    expect(container.querySelector("[data-empty-state]")).not.toBeNull();
  });
});

describe("PromotionTab", () => {
  it("creates in Infloww's pop-up with its fields and sends OF Manager's body (audience list, offer expiration)", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Fall" } });
    choose(within(dlg).getByRole("combobox", { name: "User type" }), "Both new and expired");
    fireEvent.click(within(dlg).getByLabelText("First-month discount"));
    choose(within(dlg).getByRole("combobox", { name: "Offer limit" }), "No limits");
    choose(within(dlg).getByRole("combobox", { name: "Offer expiration" }), "14 days");
    await waitFor(() => expect(within(dlg).getByRole("combobox", { name: "Discount percent" })).toBeTruthy());
    choose(within(dlg).getByRole("combobox", { name: "Discount percent" }), "30% discount");
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/promotions", {
      account_id: "a1", name: "Fall", discount: 30, subscribe_counts: 0, subscribe_days: 14, finish_days: 14,
      message: "", promo_type: ["all", "expired"], auto_reactivate: true, expect_taken_from: 1, preempt: false,
    }, { cellAccountId: "a1" }));
    expect(window.confirm).not.toHaveBeenCalled();
  });

  it("a Free trial starts with Keep running off: no limit field, no Takeover line, sends auto_reactivate false", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    const keep = within(dlg).getByRole("checkbox", { name: /Keep running/ }) as HTMLInputElement;
    expect(keep.checked).toBe(false);
    expect(within(dlg).queryByRole("combobox", { name: "Re-create limit" })).toBeNull();
    expect(dlg.querySelector("[data-takeover]")).toBeNull();
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/promotions", expect.objectContaining({ name: "Week", auto_reactivate: false }), { cellAccountId: "a1" }));
    expect(post.mock.calls[0][1]).not.toHaveProperty("recreate_limit");
    expect(post.mock.calls[0][1]).not.toHaveProperty("expect_taken_from");
    expect(post.mock.calls[0][1]).not.toHaveProperty("preempt");
    expect(within(dlg).queryByRole("checkbox", { name: /Re-create at 90% filled/ })).toBeNull();
  });

  it("Re-create at 90% filled: ticked under Keep running on its own 44 px indented row, sent with it", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    fireEvent.click(within(dlg).getByLabelText("First-month discount"));
    const tick = within(dlg).getByRole("checkbox", { name: /Re-create at 90% filled/ }) as HTMLInputElement;
    expect(tick.checked).toBe(true);
    expect(tick.disabled).toBe(false);
    const row = tick.closest("label")!;
    expect(row.className).toContain("min-h-11");
    expect(row.className).toContain("pl-6");
    fireEvent.click(tick);
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/promotions",
      expect.objectContaining({ auto_reactivate: true, preempt: false }), { cellAccountId: "a1" }));
  });

  it.each<[string, string]>([["under 10", "5 subscribers"], ["unlimited", "No limits"]])(
    "Re-create at 90% filled with an Offer limit %s: disabled with a hint that wraps, sends false", async (_name, limit) => {
      mount(<PromotionTab accountId="a1" />);
      await screen.findByText("Live week");
      fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
      const dlg = screen.getByRole("dialog", { name: "Create promotion" });
      fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
      fireEvent.click(within(dlg).getByLabelText("First-month discount"));
      choose(within(dlg).getByRole("combobox", { name: "Offer limit" }), limit);
      const tick = within(dlg).getByRole("checkbox", { name: /Re-create at 90% filled/ }) as HTMLInputElement;
      expect(tick.disabled).toBe(true);
      expect(tick.checked).toBe(false);
      const hint = within(dlg).getByText("Needs an Offer limit of 10 or more");
      expect(hint.className).toContain("break-words");
      fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
      await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/promotions",
        expect.objectContaining({ auto_reactivate: true, preempt: false }), { cellAccountId: "a1" }));
    });

  it("a Free trial ticked offers a full-width Re-create limit (No limit default), names the campaign it takes from, and confirms after", async () => {
    post.mockResolvedValue({ id: 3, auto_reactivate: true, keep_running_taken_from: { id: 1, name: "Live week" } });
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    fireEvent.click(within(dlg).getByRole("checkbox", { name: /Keep running/ }));
    const limit = within(dlg).getByRole("combobox", { name: "Re-create limit" });
    expect(limit.className).toContain("w-full");
    expect(optionsOf(limit)).toEqual(["No limit", ...Array.from({ length: 10 }, (_, i) => `${i + 1} re-create${i ? "s" : ""}`)]);
    expect(limit.textContent).toContain("No limit");
    choose(limit, "5 re-creates");
    const line = dlg.querySelector("[data-takeover]")!;
    expect(line.textContent).toBe("Keep running moves from “Live week” to this promotion.");
    expect(line.className).toContain("break-words");
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/promotions", expect.objectContaining({
      auto_reactivate: true, recreate_limit: 5, expect_taken_from: 1 }), { cellAccountId: "a1" }));
    expect(await screen.findByText("Created. Took Keep running from “Live week”.")).toBeTruthy();
  });

  it("W30 F14 Create promotion waits for the campaigns, so the Takeover it sends is the Kept one", async () => {
    let answer: (v: unknown) => void = () => {};
    get.mockImplementation((path: string) => path.startsWith("/admin/promotions")
      ? new Promise((r) => { answer = r; }) : Promise.resolve({}));
    post.mockResolvedValue({ id: 3, auto_reactivate: true, keep_running_taken_from: { id: 1, name: "Live week" } });
    mount(<PromotionTab accountId="a1" />);
    const open = screen.getByRole("button", { name: "Create promotion" }) as HTMLButtonElement;
    expect(open.disabled).toBe(true);
    answer({ campaigns: CAMPAIGNS, of_available: true });
    await waitFor(() => expect(open.disabled).toBe(false));
    fireEvent.click(open);
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    fireEvent.click(within(dlg).getByLabelText("First-month discount"));
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/promotions", expect.objectContaining({ expect_taken_from: 1 }), { cellAccountId: "a1" }));
  });

  it("a Free trial with unlimited claims can't keep running: refused before any create", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    fireEvent.click(within(dlg).getByRole("checkbox", { name: /Keep running/ }));
    choose(within(dlg).getByRole("combobox", { name: "Offer limit" }), "No limits");
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    expect((await within(dlg).findByRole("alert")).textContent).toMatch(/unlimited claims can't keep running/);
    expect(post).not.toHaveBeenCalled();
  });

  it("Keep running moved meanwhile: the relay's 409 line, the Takeover line follows, the next Create sends it", async () => {
    const message = "Keep running is now on “Other” — check the form and create again.";
    post.mockRejectedValueOnce(new RelayError(409, { detail: {
      reason: "keep_running_moved", taken_from: { id: 9, name: "Other" }, message } }));
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    fireEvent.click(within(dlg).getByLabelText("First-month discount"));
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    expect((await within(dlg).findByRole("alert")).textContent).toBe(message);
    expect(dlg.querySelector("[data-takeover]")!.textContent).toBe("Keep running moves from “Other” to this promotion.");
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(post).toHaveBeenLastCalledWith("/admin/promotions", expect.objectContaining({ expect_taken_from: 9 }), { cellAccountId: "a1" }));
    expect(post.mock.calls[0][1]).toMatchObject({ expect_taken_from: 1 });
  });

  it("a create the relay could not arm still closes, and says why Keep running is off", async () => {
    post.mockResolvedValue({ id: 3, auto_reactivate: false, auto_reactivate_refused: "this campaign isn't linked to an OnlyFans promo" });
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    expect(await screen.findByText("Created, but Keep running is off: this campaign isn't linked to an OnlyFans promo.")).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Create promotion" })).toBeNull();
  });

  it.each([
    ["Keep running ticked, adoptable", "It shows here once OnlyFans lists it; tick Keep running then",
     "Sent, but OnlyFans hasn't confirmed it. It shows here once OnlyFans lists it; tick Keep running then."],
    ["Keep running ticked, not adoptable",
     "It shows here once OnlyFans lists it, as an OnlyFans-only promo Keep running can't be ticked on",
     "Sent, but OnlyFans hasn't confirmed it. It shows here once OnlyFans lists it, as an OnlyFans-only promo Keep running can't be ticked on."],
    ["plain create: no tick promised", undefined, "Sent, but OnlyFans hasn't confirmed it. It shows here once OnlyFans lists it."],
  ])("rv_c14 a create OnlyFans answered without the promo says unconfirmed, never Created (%s)", async (_, refused, line) => {
    post.mockResolvedValue({ id: null, of_promo_id: null, name: "Week", create: "unknown", auto_reactivate: false,
      ...(refused ? { auto_reactivate_refused: refused } : {}) });
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    expect(await screen.findByText(line)).toBeTruthy();
    expect(screen.queryByText(/^Created/)).toBeNull();
  });

  it("an earlier create with no answer: the relay's line, then \"create anyway\" resends clearing it", async () => {
    const message = "An earlier create (30% off, 5 claims) got no answer from OnlyFans and isn't on its list. " +
      "If it did not go through, create anyway.";
    post.mockRejectedValueOnce(new RelayError(409, { detail: { reason: "create_unresolved", id: 7, message, terms: {} } }));
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    expect(within(dlg).queryByRole("button", { name: /create anyway/ })).toBeNull();
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    expect((await within(dlg).findByRole("alert")).textContent).toBe(message);
    fireEvent.click(within(dlg).getByRole("button", { name: "It did not go through — create anyway" }));
    await waitFor(() => expect(post).toHaveBeenLastCalledWith("/admin/promotions",
      expect.objectContaining({ name: "Week", resolve_open: 7 }), { cellAccountId: "a1" }));
    expect(post.mock.calls[0][1]).not.toHaveProperty("resolve_open");
  });

  it("W30 F20 an earlier create the relay found on OnlyFans (409 create_landed): the dialog closes, its line shows, the list refreshes", async () => {
    const message = "The earlier create (30% off, 5 claims) did go through on OnlyFans — it's on the list now, so nothing new was sent.";
    post.mockRejectedValueOnce(new RelayError(409, { detail: { reason: "create_landed", id: 7, of_promo_id: 900, message } }));
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    const reads = () => get.mock.calls.filter(([p]) => String(p).startsWith("/admin/promotions")).length;
    const before = reads();
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Summer free week"), { target: { value: "Week" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Create promotion" })).toBeNull();
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("W30 F24 a Delete the relay refuses while a create is out (409 create_in_flight) shows its line", async () => {
    const message = "A promotion create for this Creator is still waiting on OnlyFans.";
    const del = relay.delete as unknown as Mock;
    del.mockReset();
    del.mockRejectedValueOnce(new RelayError(409, { detail: { reason: "create_in_flight", message } }));
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("switch", { name: "Show expired" }));
    await screen.findByText("Old one");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("/admin/promotions/2", { cellAccountId: "a1" }));
    expect(await screen.findByText(message)).toBeTruthy();
  });

  it("lists only campaigns on offer until Show expired, in Infloww's table with bundles under it", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    expect(screen.queryByText("Old one")).toBeNull();
    const table = screen.getByRole("table", { name: "Campaigns" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Promo", "Claims", "Revenue", "Actions"]);
    expect(within(table).getByText("2 / 10")).toBeTruthy();
    expect(within(table).getByText(/Oct\. 01, 2026 \| For expired and new subscribers/)).toBeTruthy();
    expect(screen.getByText(/Total: 1 record/)).toBeTruthy();
    const bundles = screen.getByRole("region", { name: "Subscription bundles" });
    expect(table.compareDocumentPosition(bundles) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Show expired" }));
    expect(await screen.findByText("Old one")).toBeTruthy();
    expect(screen.getByText("0 / ∞")).toBeTruthy();
  });

  it("Deactivate asks Infloww's confirm, then turns Keep running off first and stops the offer on OF", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Deactivate" }));
    const dlg = screen.getByRole("dialog", { name: "Deactivate the campaign?" });
    expect(post).not.toHaveBeenCalled();
    fireEvent.click(within(dlg).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/of/v2/promotions/501/finish", undefined, { accountId: "a1" }));
    expect(patch).toHaveBeenCalledWith("/admin/promotions/1", { auto_reactivate: false }, { cellAccountId: "a1" });
    expect(patch.mock.invocationCallOrder[0]).toBeLessThan(post.mock.invocationCallOrder[0]);
  });

  it("Cancel on the Deactivate confirm sends nothing", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Deactivate" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Deactivate the campaign?" })).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(post).not.toHaveBeenCalled();
    expect(patch).not.toHaveBeenCalled();
  });

  const withRule = (rule: Record<string, unknown> | null) => {
    const base = get.getMockImplementation()!;
    get.mockImplementation((path: string) =>
      path.startsWith("/admin/automation-rules") ? Promise.resolve({ rules: rule ? [rule] : [] }) : base(path));
  };
  const RULE = { id: 9, kind: "promo_reactivate", is_enabled: true, every_seconds: 3600,
    payload: { dry_run: false, cooldown_minutes: 2, max_reactivations: 0 },
    last_run: { status: "ok", stats: { reactivated: 1, errors: 0 }, started_at: null, error_text: null } };

  it("Auto-activate is a read-only status row: no switch, Settings or Check now; Keep running is the one control", async () => {
    withRule(RULE);
    mount(<PromotionTab accountId="a1" />);
    const row = await screen.findByRole("region", { name: "Auto-activate campaign" });
    expect(await within(row).findByText("Keeping “Live week” running")).toBeTruthy();
    await waitFor(() => expect(within(row).getByText(/Last check:/)).toBeTruthy());
    expect(within(row).queryByRole("switch")).toBeNull();
    expect(within(row).queryByRole("button")).toBeNull();
    expect(within(row).queryByRole("alert")).toBeNull();
    expect(post).not.toHaveBeenCalled();
  });

  it.each<[string, Record<string, unknown> | null, string]>([
    ["missing", null, "missing"],
    ["off", { ...RULE, is_enabled: false }, "off"],
    ["an old dry-run rule", { ...RULE, payload: { dry_run: true } }, "in dry run"],
  ])("warns when a campaign is ticked but its rule is %s", async (_name, rule, word) => {
    withRule(rule);
    mount(<PromotionTab accountId="a1" />);
    const row = await screen.findByRole("region", { name: "Auto-activate campaign" });
    expect((await within(row).findByRole("alert")).textContent).toContain(`automation is ${word}`);
  });

  it("ticking Keep running on a row is the one switch (PATCH; the relay owns the rule)", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("checkbox", { name: /Keep running/ }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("/admin/promotions/1", { auto_reactivate: false }, { cellAccountId: "a1" }));
    expect(post).not.toHaveBeenCalledWith("/admin/automation-rules", expect.anything());
  });

  it("W30 F12 a row tick the relay refuses says why beside that row", async () => {
    const message = "“Live week” is already set to keep running. OnlyFans only runs one promotion at a time, so turn that one off first.";
    get.mockImplementation((path: string) => path.startsWith("/admin/promotions")
      ? Promise.resolve({ campaigns: [CAMPAIGNS[0], promo({ id: 3, of_promo_id: 503, name: "Other", discount_percent: 30 })],
        of_available: true }) : Promise.resolve({}));
    patch.mockRejectedValueOnce(new RelayError(409, { detail: message }, message));
    mount(<PromotionTab accountId="a1" />);
    const row = (await screen.findByText("Other")).closest("tr")!;
    fireEvent.click(within(row).getByRole("checkbox", { name: /Keep running/ }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("/admin/promotions/3", { auto_reactivate: true }, { cellAccountId: "a1" }));
    const alert = await within(row).findByRole("alert");
    expect(alert.textContent).toBe(message);
    expect(alert.className).toContain("break-words");
    expect(within(screen.getByText("Live week").closest("tr")!).queryByRole("alert")).toBeNull();
  });

  it("a kept row's Re-create at 90% filled PATCHes the second tick alone", async () => {
    get.mockImplementation((path: string) => path.startsWith("/admin/promotions")
      ? Promise.resolve({ campaigns: [{ ...CAMPAIGNS[0], preempt: true }], of_available: true }) : Promise.resolve({}));
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    const tick = screen.getByRole("checkbox", { name: /Re-create at 90% filled/ }) as HTMLInputElement;
    expect(tick.checked).toBe(true);
    expect(tick.closest("label")!.className).toContain("min-h-11");
    fireEvent.click(tick);
    await waitFor(() => expect(patch).toHaveBeenCalledWith("/admin/promotions/1", { preempt: false }, { cellAccountId: "a1" }));
  });

  it.each<[string, Record<string, unknown>]>([
    ["a cap under 10", { subscribe_counts: 9 }],
    ["no limit", { subscribe_counts: 0 }],
  ])("a kept row with %s: the second tick is disabled with the hint", async (_name, over) => {
    get.mockImplementation((path: string) => path.startsWith("/admin/promotions")
      ? Promise.resolve({ campaigns: [{ ...CAMPAIGNS[0], preempt: true, ...over }], of_available: true }) : Promise.resolve({}));
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    const tick = screen.getByRole("checkbox", { name: /Re-create at 90% filled/ }) as HTMLInputElement;
    expect(tick.disabled).toBe(true);
    expect(tick.checked).toBe(false);
    expect(screen.getByText("Needs an Offer limit of 10 or more")).toBeTruthy();
  });

  it("a row not kept running has no second tick", async () => {
    get.mockImplementation((path: string) => path.startsWith("/admin/promotions")
      ? Promise.resolve({ campaigns: [{ ...CAMPAIGNS[0], auto_reactivate: false, preempt: true }], of_available: true })
      : Promise.resolve({}));
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    expect(screen.queryByRole("checkbox", { name: /Re-create at 90% filled/ })).toBeNull();
  });

  it("ticking a Free trial row offers its Re-create limit first, then PATCHes it; the relay's refusal shows", async () => {
    const trial = promo({ id: 4, of_promo_id: 504, name: "Trial", discount_percent: 100 });
    get.mockImplementation((path: string) => path.startsWith("/admin/promotions")
      ? Promise.resolve({ campaigns: [trial], of_available: true }) : Promise.resolve({}));
    patch.mockRejectedValueOnce(new RelayError(422, { detail: { error: "trial_unlimited", message: "Set an Offer limit first." } }));
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Trial");
    fireEvent.click(screen.getByRole("checkbox", { name: /Keep running/ }));
    expect(patch).not.toHaveBeenCalled();
    const dlg = screen.getByRole("dialog", { name: "Keep running" });
    choose(within(dlg).getByRole("combobox", { name: "Re-create limit" }), "2 re-creates");
    fireEvent.click(within(dlg).getByRole("button", { name: "Keep running" }));
    expect((await within(dlg).findByRole("alert")).textContent).toBe("Set an Offer limit first.");
    fireEvent.click(within(dlg).getByRole("button", { name: "Keep running" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Keep running" })).toBeNull());
    expect(patch).toHaveBeenLastCalledWith("/admin/promotions/4", { auto_reactivate: true, recreate_limit: 2 }, { cellAccountId: "a1" });
  });

  it("ticking a Free trial row with No limit (the default) PATCHes no recreate_limit: indefinite", async () => {
    const trial = promo({ id: 4, of_promo_id: 504, name: "Trial", discount_percent: 100 });
    get.mockImplementation((path: string) => path.startsWith("/admin/promotions")
      ? Promise.resolve({ campaigns: [trial], of_available: true }) : Promise.resolve({}));
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Trial");
    fireEvent.click(screen.getByRole("checkbox", { name: /Keep running/ }));
    const dlg = screen.getByRole("dialog", { name: "Keep running" });
    expect(within(dlg).getByRole("combobox", { name: "Re-create limit" }).textContent).toContain("No limit");
    fireEvent.click(within(dlg).getByRole("button", { name: "Keep running" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Keep running" })).toBeNull());
    expect(patch).toHaveBeenLastCalledWith("/admin/promotions/4", { auto_reactivate: true }, { cellAccountId: "a1" });
  });
});

describe("Profile promotion's Add fans to list", () => {
  let setting: { enabled: boolean; list_id: string | null; list_name: string | null };
  let settingFails: boolean;
  let extraLists: { id: number; name: string; type: string }[];
  beforeEach(() => {
    setting = { enabled: false, list_id: null, list_name: null };
    settingFails = false;
    extraLists = [];
    get.mockImplementation((path: string) => {
      if (path.startsWith("/admin/promo-list")) {
        return settingFails ? Promise.reject(new Error("500 Internal Server Error")) : Promise.resolve(setting);
      }
      if (path.startsWith("/api/of/v2/lists")) {
        return Promise.resolve({ list: [{ id: 800001, name: "VIP", type: "custom" }, { id: 800002, name: "Whales", type: "custom" },
          { id: "following", name: "Following", type: "build-in" }, ...extraLists], hasMore: false });
      }
      if (path.startsWith("/admin/promotions")) return Promise.resolve({ campaigns: [], of_available: true });
      if (path === "/api/of/v2/users/me") return Promise.resolve({ subscribePrice: 10, subscriptionBundles: [] });
      return Promise.resolve({});
    });
    put.mockImplementation((_p: string, body: Record<string, unknown>) =>
      Promise.resolve({ enabled: body.enabled, list_id: body.list_id, list_name: body.list_name }));
  });
  const select = () => screen.getByRole("combobox", { name: "Add fans to list" }) as HTMLButtonElement;
  const toggle = () => screen.getByRole("switch", { name: "Add fans to list" }) as HTMLButtonElement;
  const dialog = (name: string) => screen.getByRole("dialog", { name });
  const answer = (name: string, button: "Cancel" | "Confirm") =>
    fireEvent.click(within(dialog(name)).getByRole("button", { name: button }));

  it("sits on Profile promotion above Campaign insights, after Auto-activate", async () => {
    mount(<PromotionTab accountId="a1" />);
    const row = await screen.findByRole("region", { name: "Add fans to list" });
    const insights = screen.getByRole("region", { name: "Campaign insights" });
    const auto = screen.getByRole("region", { name: "Auto-activate campaign" });
    expect(auto.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(row.compareDocumentPosition(insights) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("offers the custom lists; the switch needs a list; the first pick turns it on with no confirm", async () => {
    mount(<PromoListRow accountId="a1" />);
    await waitFor(() => expect(optionsOf(select())).toEqual(["None", "VIP", "Whales"]));
    expect(toggle().disabled).toBe(true);
    expect(screen.getByText("Adds every promotion's fans to this OnlyFans list, then new claimers about hourly."))
      .toHaveAttribute("title", "Adds every promotion's fans to this OnlyFans list now. Fans who claim later are added " +
        "when the figures are next read from OnlyFans, about every hour. Fans already added stay in it.");
    choose(select(), "Whales");
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/promo-list",
      { account_id: "a1", enabled: true, list_id: "800002", list_name: "Whales" }, { cellAccountId: "a1" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(toggle().getAttribute("aria-checked")).toBe("true"));
    expect(select().textContent).toContain("Whales");
  });

  it("asks Modify list? before another list; Cancel keeps the stored one", async () => {
    setting = { enabled: true, list_id: "800001", list_name: "VIP" };
    mount(<PromoListRow accountId="a1" />);
    await waitFor(() => expect(select().textContent).toContain("VIP"));
    choose(select(), "Whales");
    expect(within(dialog("Modify list?")).getByText("Editing the list will not affect already-added fans")).toBeTruthy();
    answer("Modify list?", "Cancel");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(put).not.toHaveBeenCalled();
    expect(select().textContent).toContain("VIP");
    choose(select(), "Whales");
    answer("Modify list?", "Confirm");
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/promo-list",
      { account_id: "a1", enabled: true, list_id: "800002", list_name: "Whales" }, { cellAccountId: "a1" }));
  });

  it("asks Delete the list? before None or switching off; Cancel leaves it on", async () => {
    setting = { enabled: true, list_id: "800001", list_name: "VIP" };
    mount(<PromoListRow accountId="a1" />);
    await waitFor(() => expect(toggle().getAttribute("aria-checked")).toBe("true"));
    fireEvent.click(toggle());
    answer("Delete the list?", "Cancel");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(put).not.toHaveBeenCalled();
    expect(toggle().getAttribute("aria-checked")).toBe("true");
    fireEvent.click(toggle());
    answer("Delete the list?", "Confirm");
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/promo-list",
      { account_id: "a1", enabled: false, list_id: "800001", list_name: "VIP" }, { cellAccountId: "a1" }));
    await waitFor(() => expect(toggle().getAttribute("aria-checked")).toBe("false"));
    fireEvent.click(toggle());
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(put).toHaveBeenLastCalledWith("/admin/promo-list",
      { account_id: "a1", enabled: true, list_id: "800001", list_name: "VIP" }, { cellAccountId: "a1" }));
    await waitFor(() => expect(toggle().getAttribute("aria-checked")).toBe("true"));
    choose(select(), "None");
    answer("Delete the list?", "Confirm");
    await waitFor(() => expect(put).toHaveBeenLastCalledWith("/admin/promo-list",
      { account_id: "a1", enabled: false, list_id: null, list_name: null }, { cellAccountId: "a1" }));
  });

  it("another list keeps the switch off when it was off; a first pick from None turns it on", async () => {
    setting = { enabled: false, list_id: "800001", list_name: "VIP" };
    mount(<PromoListRow accountId="a1" />);
    await waitFor(() => expect(select().textContent).toContain("VIP"));
    choose(select(), "Whales");
    answer("Modify list?", "Confirm");
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/promo-list",
      { account_id: "a1", enabled: false, list_id: "800002", list_name: "Whales" }, { cellAccountId: "a1" }));
    await waitFor(() => expect(select().textContent).toContain("Whales"));
    expect(toggle().getAttribute("aria-checked")).toBe("false");
  });

  it("a failed settings read disables the row and says so, so nothing overwrites the stored setting", async () => {
    settingFails = true;
    mount(<PromoListRow accountId="a1" />);
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't read this setting. Reload to try again.");
    expect(select().disabled).toBe(true);
    expect(toggle().disabled).toBe(true);
    fireEvent.click(toggle());
    expect(put).not.toHaveBeenCalled();
  });

  it("cuts a long list name to the relay's 64 characters", async () => {
    const long = "Fans from the autumn promotion who claimed the free week and then renewed twice";
    extraLists = [{ id: 800003, name: long, type: "custom" }];
    mount(<PromoListRow accountId="a1" />);
    await waitFor(() => expect(optionsOf(select())).toContain(long));
    choose(select(), long);
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/promo-list",
      { account_id: "a1", enabled: true, list_id: "800003", list_name: long.slice(0, 64) }, { cellAccountId: "a1" }));
    expect(long.length).toBeGreaterThan(64);
  });

  it("keeps showing a stored list OnlyFans no longer has, and shows a save error", async () => {
    setting = { enabled: true, list_id: "800009", list_name: "Old promo fans" };
    put.mockRejectedValue(new Error("OnlyFans said no"));
    mount(<PromoListRow accountId="a1" />);
    await waitFor(() => expect(optionsOf(select())).toEqual(["None", "Old promo fans", "VIP", "Whales"]));
    expect(select().textContent).toContain("Old promo fans");
    fireEvent.click(toggle());
    answer("Delete the list?", "Confirm");
    expect((await screen.findByRole("alert")).textContent).toContain("OnlyFans said no");
  });
});

const figures = (over: Record<string, unknown>) => ({
  earnings_cents: null, earnings_net_cents: null, fans_who_spent: null, fans_counted: null, claimers: null,
  spend_unknown: 0, net_missing_count: 0, ...over,
});

describe("PromotionTab Revenue", () => {
  it("shows Infloww's Revenue over \"from N fans\", with Spend/Claim and AEPS, and — before the first read", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/admin/promotions")) {
        return Promise.resolve({
          campaigns: [
            { ...CAMPAIGNS[0], metrics: figures({ earnings_cents: 9000, earnings_net_cents: 7200, fans_who_spent: 1, fans_counted: 2, claimers: 2 }) },
            { ...CAMPAIGNS[1], status: "active", metrics: figures({}) },
          ],
          of_available: true, metrics_updated_at: new Date(Date.now() - 5 * 60_000).toISOString(), metrics_refreshing: false,
        });
      }
      return Promise.resolve({});
    });
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    const [a, b] = [...document.querySelectorAll<HTMLElement>("[data-revenue]")];
    expect(a.textContent).toBe("$72from 1 fanSpend/Claim 50.00%AEPS $36");
    expect(b.textContent).toBe("—Spend/Claim —AEPS —");
    expect(document.querySelector("[data-metrics-updated]")?.textContent).toMatch(/Revenue updated 5 min ago/);
  });

  it("shows Sync beside Data updated on <timestamp>, Total: N record(s) when <= PAGE_SIZE or empty, and no dead Learn more button", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    const insights = screen.getByRole("region", { name: "Campaign insights" });
    expect(screen.queryByRole("button", { name: "Learn more" })).toBeNull();
    expect(within(insights).getByText(/Data updated on [A-Z][a-z]{2} \d{2}, \d{4}/)).toBeTruthy();
    expect(within(insights).getByText("Total: 1 record")).toBeTruthy();
    const reads = () => get.mock.calls.filter(([p]) => String(p).startsWith("/admin/promotions")).length;
    const before = reads();
    fireEvent.click(within(insights).getByRole("button", { name: "Sync" }));
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
    fireEvent.click(within(insights).getByRole("switch", { name: "Show expired" }));
    expect(await within(insights).findByText("Total: 2 records")).toBeTruthy();
  });

  it("shows Total: 0 records when no campaigns match", async () => {
    get.mockImplementation((path: string) => path.startsWith("/admin/promotions")
      ? Promise.resolve({ campaigns: [], of_available: true }) : Promise.resolve({}));
    mount(<PromotionTab accountId="a1" />);
    const insights = await screen.findByRole("region", { name: "Campaign insights" });
    await waitFor(() => expect(within(insights).getByText("Total: 0 records")).toBeTruthy());
  });

  it("CreatePromotionModal puts User type before Name and labels the textarea Message (optional):", async () => {
    mount(<PromotionTab accountId="a1" />);
    await screen.findByText("Live week");
    fireEvent.click(screen.getByRole("button", { name: "Create promotion" }));
    const dlg = screen.getByRole("dialog", { name: "Create promotion" });
    const userType = within(dlg).getByRole("combobox", { name: "User type" });
    const nameInput = within(dlg).getByLabelText("Name");
    expect(userType.compareDocumentPosition(nameInput) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(dlg).getByLabelText("Message (optional):").tagName).toBe("TEXTAREA");
  });
});

describe("Profile promotion copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["unconfirmed", (p) => unconfirmedText(p), "onlyfans", "Sent, but OnlyFans hasn't confirmed it. It shows here once OnlyFans lists it."],
    ["unconfirmed", (p) => unconfirmedText(p), "privacy", "Sent, but privacy.com.br hasn't confirmed it. It shows here once privacy.com.br lists it."],
    ["unconfirmed, refused", (p) => unconfirmedText(p, "the cap is full"), "onlyfans", "Sent, but OnlyFans hasn't confirmed it. the cap is full."],
    ["unconfirmed, refused", (p) => unconfirmedText(p, "the cap is full"), "privacy", "Sent, but privacy.com.br hasn't confirmed it. the cap is full."],
    ["unreachable", (p) => unreachableText(p, "showing saved campaigns only."), "onlyfans", "OnlyFans not reachable — showing saved campaigns only."],
    ["unreachable", (p) => unreachableText(p, "showing saved campaigns only."), "privacy", "privacy.com.br not reachable — showing saved campaigns only."],
    ["refresh title", readAgainTitle, "onlyfans", `${EXTRA_LABEL}: read OnlyFans again`],
    ["refresh title", readAgainTitle, "privacy", `${EXTRA_LABEL}: read privacy.com.br again`],
    ["create lead", realPromoLead, "onlyfans", "Creates a real OnlyFans promotion: "],
    ["create lead", realPromoLead, "privacy", "Creates a real privacy.com.br promotion: "],
    ["list help", promoListHelp, "onlyfans", "Adds every promotion's fans to this OnlyFans list, then new claimers about hourly."],
    ["list help", promoListHelp, "privacy", "Adds every promotion's fans to this privacy.com.br list, then new claimers about hourly."],
    ["list detail", promoListDetail, "onlyfans", "Adds every promotion's fans to this OnlyFans list now. Fans who claim later are added when the figures are next read from OnlyFans, about every hour. Fans already added stay in it."],
    ["list detail", promoListDetail, "privacy", "Adds every promotion's fans to this privacy.com.br list now. Fans who claim later are added when the figures are next read from privacy.com.br, about every hour. Fans already added stay in it."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
