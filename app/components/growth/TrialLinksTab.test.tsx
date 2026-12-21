import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});
const auth = vi.hoisted(() => ({ owner: true }));
vi.mock("@/contexts/UserContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/UserContext")>()),
  useUser: () => ({ user: auth.owner ? { user_id: "owner-1" } : null }),
}));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));
vi.mock("@/contexts/ChatterContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/ChatterContext")>()),
  useChatter: () => ({ chatter: null }),
}));

import TrialLinksTab, { deleteBody, metricsTitle, refreshTitle } from "@/components/growth/TrialLinksTab";
import { unreachableText } from "@/components/growth/LinksListFrame";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;
const put = relay.put as unknown as Mock;
const del = relay.delete as unknown as Mock;

const figures = (over: Record<string, unknown>) => ({
  earnings_cents: null, earnings_net_cents: null, fans_who_spent: null, fans_counted: null, claimers: null,
  spend_unknown: 0, net_missing_count: 0, ...over,
});
const trial = (over: Record<string, unknown>) => ({
  id: null, of_trial_id: 9001, name: "Trial", url: "https://of.test/t", subscribe_days: 7, subscribe_counts: 0,
  claim_counts: 4, clicks_count: 40, expired_at: null, status: "active", created_at: null, source: "onlyfans",
  metrics: figures({}), promo_cost_cents: null, link_source: null, tags: [], ...over,
});

let links: unknown[] = [];
let extra: Record<string, unknown> = {};
beforeEach(() => {
  auth.owner = true;
  [get, post, put, del].forEach((m) => m.mockReset());
  links = [];
  extra = {};
  get.mockImplementation((path: string) => {
    if (path.startsWith("/admin/trial-links")) return Promise.resolve({ links, of_available: true, ...extra });
    if (path.startsWith("/admin/link-metrics/fans")) return Promise.resolve({ fans: [], ledger_since: null, walked_at: null, refreshing: false });
    if (path.startsWith("/api/of/v2/lists")) {
      return Promise.resolve({ list: [{ id: 800002, name: "Whales", type: "custom" }, { id: "fans", name: "Fans", type: "build-in" },
        { id: 800001, name: "VIP", type: "custom" }], hasMore: false });
    }
    return Promise.resolve({});
  });
  post.mockResolvedValue({});
  put.mockResolvedValue({});
  del.mockResolvedValue({});
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const mount = () => renderWithProviders(<TrialLinksTab accountId="a1" onAccountChange={() => {}} />);

function choose(combobox: HTMLElement, option: string | RegExp) {
  fireEvent.click(combobox);
  fireEvent.click(screen.getByRole("option", { name: option }));
}

function optionsOf(combobox: HTMLElement): string[] {
  fireEvent.click(combobox);
  const out = within(screen.getByRole("listbox")).getAllByRole("option").map((o) => o.textContent ?? "");
  fireEvent.click(combobox);
  return out;
}

const rowOf = (name: string) => screen.getByText(name).closest("tr")!;
const metric = (row: string, title: string) => rowOf(row).querySelector(`[data-metric="${title}"]`)?.textContent;

describe("TrialLinksTab on the Tracking links frame", () => {
  it("draws the frame: Create free trial link, the search, the switches and Infloww's columns; Dashboard tab first for owner", async () => {
    links = [trial({ of_trial_id: 9002, name: "Fresh link", claim_counts: 1 })];
    mount();
    await screen.findByText("Fresh link");
    const createBtn = screen.getByRole("button", { name: "Create free trial link" });
    expect(createBtn).toBeTruthy();
    expect(createBtn.querySelector("svg")).toBeNull();
    expect(screen.getByRole("button", { name: "Export" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Batch edit" })).toBeTruthy();
    expect(within(rowOf("Fresh link")).getByRole("button", { name: "Copy link" })).toHaveClass("text-accent");
    const openLink = within(rowOf("Fresh link")).getByRole("link", { name: "Open Fresh link" });
    expect(openLink.getAttribute("href")).toBe("https://of.test/t");
    expect(openLink.getAttribute("target")).toBe("_blank");
    expect(openLink.getAttribute("rel")).toBe("noreferrer");
    expect(screen.getByPlaceholderText("Search free trial link name")).toBeTruthy();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Dashboard", "Links list", "Share links"]);
    const deact = screen.getByRole("switch", { name: "Show deactivated links" });
    expect(deact).toHaveProperty("disabled", false);
    expect(deact.getAttribute("aria-checked")).toBe("false");
    expect(screen.getByRole("switch", { name: "Show net earnings" }).getAttribute("aria-checked")).toBe("true");
    const heads = within(screen.getByRole("table", { name: "Links list" })).getAllByRole("columnheader").map((h) => h.textContent);
    expect(heads).toEqual(["", "Free trial links", "Date created", "Claim", "Spend/Claim", "Promo cost", "Earnings",
      "Fans who spent", "Profit", "AEPS", "ROI", "Actions"]);
    expect(metric("Fresh link", "Claim")).toBe("1 / ∞");
  });

  it("Show deactivated links toggles status === finished rows in Links list", async () => {
    links = [
      trial({ of_trial_id: 9001, name: "Active link", status: "active" }),
      trial({ of_trial_id: 9002, name: "Spent link", status: "finished" }),
    ];
    mount();
    await screen.findByText("Active link");
    expect(screen.queryByText("Spent link")).toBeNull();
    fireEvent.click(screen.getByRole("switch", { name: "Show deactivated links" }));
    expect(screen.getByText("Spent link")).toBeTruthy();
    expect(within(rowOf("Spent link")).queryByRole("link", { name: "Open Spent link" })).toBeNull();
    fireEvent.click(screen.getByRole("switch", { name: "Show deactivated links" }));
    expect(screen.queryByText("Spent link")).toBeNull();
  });

  it("non-owner sees only Links list tab and never the Dashboard KPIs", async () => {
    auth.owner = false;
    links = [
      trial({
        of_trial_id: 9001, name: "Active link", claim_counts: 4, promo_cost_cents: 5000,
        metrics: figures({ earnings_cents: 15000, earnings_net_cents: 12000, fans_who_spent: 2, fans_counted: 4, claimers: 4 }),
      }),
    ];
    mount();
    await screen.findByText("Active link");
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Links list"]);
    expect(screen.queryByRole("tab", { name: "Dashboard" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "Share links" })).toBeNull();
    expect(screen.queryByText(/Avg ROI|Total claims|Total earnings/)).toBeNull();
    expect(screen.queryByRole("switch", { name: "Show net earnings" })).toBeNull();
    const heads = within(screen.getByRole("table", { name: "Links list" })).getAllByRole("columnheader").map((h) => h.textContent);
    expect(heads).toEqual(["", "Free trial links", "Date created", "Claim", "Actions"]);
    expect(screen.queryByText(/\$50|\$120|\$150|50\.00%|ROI|Spend\/Claim|Earnings|Profit|AEPS/)).toBeNull();
  });

  it("the search filters by name, and an empty table says No data", async () => {
    links = [trial({ of_trial_id: 9002, name: "Fresh link" })];
    mount();
    await screen.findByText("Fresh link");
    fireEvent.change(screen.getByPlaceholderText("Search free trial link name"), { target: { value: "zzz" } });
    expect(screen.queryByText("Fresh link")).toBeNull();
    expect(screen.getByText("No data")).toBeTruthy();
  });

  it("while the Creators load: placeholder rows, no No data and no OnlyFans-not-reachable notice", () => {
    renderWithProviders(<TrialLinksTab accountId={null} onAccountChange={() => {}} accountsLoading />);
    const table = screen.getByRole("table", { name: "Links list" });
    expect(table.querySelectorAll("tbody [data-loading]").length).toBeGreaterThan(0);
    expect(screen.queryByText("No data")).toBeNull();
    expect(screen.queryByText(/not reachable/)).toBeNull();
  });

  it("says OnlyFans is not reachable only once the list read answers so", async () => {
    links = [trial({ id: 3, of_trial_id: null, name: "Saved link", source: "mirror" })];
    extra = { of_available: false };
    mount();
    await screen.findByText("Saved link");
    expect(screen.getByText(/OnlyFans not reachable/)).toBeTruthy();
  });
});

describe("TrialLinksTab Create", () => {
  const field = (k: string) => document.getElementById(`trial-new-${k}`) as HTMLInputElement | HTMLSelectElement;
  async function open() {
    links = [trial({ of_trial_id: 9002, name: "Fresh link" })];
    extra = { sources: ["Reddit"], tags: ["spring"] };
    mount();
    await screen.findByText("Fresh link");
    fireEvent.click(screen.getByRole("button", { name: "Create free trial link" }));
    return screen.getByRole("dialog", { name: "Create free trial link" });
  }
  async function fill() {
    const dlg = await open();
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Twitter 7-day"), { target: { value: "Reddit May" } });
    for (const k of ["source", "cost", "tag", "list"]) expect(field(k).disabled).toBe(false);
    fireEvent.change(field("source"), { target: { value: "Reddit" } });
    fireEvent.change(field("cost"), { target: { value: "40" } });
    fireEvent.change(field("tag"), { target: { value: "may" } });
    await waitFor(() => expect(field("list").textContent).not.toMatch(/Loading/));
    expect(optionsOf(field("list"))).toEqual(["None", "VIP", "Whales"]);
    choose(field("list"), "Whales");
    return dlg;
  }

  it("creates with Infloww's/OF's fields, sending the offer expiration", async () => {
    const dlg = await open();
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Twitter 7-day"), { target: { value: "  Reddit" } });
    choose(within(dlg).getByRole("combobox", { name: "Offer limit" }), "50 subscribers");
    choose(within(dlg).getByRole("combobox", { name: "Offer expiration" }), "No expiration");
    choose(within(dlg).getByRole("combobox", { name: "Free trial duration" }), "1 month");
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/trial-links", {
      account_id: "a1", name: "Reddit", subscribe_counts: 50, expire_days: 0, subscribe_days: 30,
    }, { cellAccountId: "a1" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("sends the four fields with OnlyFans' fields in one request, then closes", async () => {
    post.mockResolvedValue({ of_trial_id: 9100, name: "Reddit May", meta_saved: true });
    const dlg = await fill();
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post).toHaveBeenCalledWith("/admin/trial-links", {
      account_id: "a1", name: "Reddit May", subscribe_counts: 10, expire_days: 7, subscribe_days: 7,
      promo_cost: 40, source: "Reddit", tags: ["may"], list_id: "800002", list_name: "Whales",
    }, { cellAccountId: "a1" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("refuses a promo cost that is not an amount, and sends nothing", async () => {
    const dlg = await fill();
    fireEvent.change(field("cost"), { target: { value: "12.345" } });
    const btn = within(dlg).getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    fireEvent.click(btn);
    expect(post).not.toHaveBeenCalled();
  });

  it("says the fields were not saved when the reply says so, in place of the form", async () => {
    post.mockResolvedValue({ of_trial_id: null, name: "Reddit May", meta_saved: false });
    const dlg = await fill();
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    expect((await within(dlg).findByRole("alert")).textContent)
      .toBe("Link created; Source, Promo cost, Tag and List weren't saved. Use Edit.");
    expect(within(dlg).queryByRole("button", { name: "Save" })).toBeNull();
    fireEvent.click(within(dlg).getAllByRole("button", { name: "Close" }).at(-1)!);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("places Free trial link name (required) and Source before Offer limit, Offer expiration, and Free trial duration", async () => {
    const dlg = await open();
    const order = [
      within(dlg).getByLabelText(/^Free trial link name/),
      within(dlg).getByLabelText(/^Source/),
      within(dlg).getByRole("combobox", { name: "Offer limit" }),
      within(dlg).getByRole("combobox", { name: "Offer expiration" }),
      within(dlg).getByRole("combobox", { name: "Free trial duration" }),
      within(dlg).getByLabelText(/^Promo cost/),
      within(dlg).getByLabelText(/^Tag/),
      within(dlg).getByLabelText(/^List/),
    ];
    for (let i = 1; i < order.length; i++) {
      expect(order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    const nameLabel = within(dlg).getByText("Free trial link name").closest("label")!;
    expect(nameLabel.textContent).toBe("Free trial link name");
    expect(nameLabel.textContent).not.toContain("Optional");
  });

  it("asks for the name, and sends no field keys when none is filled", async () => {
    const dlg = await open();
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    expect(within(dlg).getByRole("alert").textContent).toBe("This is a required field");
    expect(post).not.toHaveBeenCalled();
    fireEvent.change(within(dlg).getByPlaceholderText("e.g. Twitter 7-day"), { target: { value: "Plain" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/trial-links", {
      account_id: "a1", name: "Plain", subscribe_counts: 10, expire_days: 7, subscribe_days: 7,
    }, { cellAccountId: "a1" }));
  });
});

describe("TrialLinksTab figures, filters, Edit, Details and Delete", () => {
  const LINKS = [
    trial({ id: 7, of_trial_id: 9001, name: "Reddit 7-day", promo_cost_cents: 5000, link_source: "Reddit", tags: ["spring"],
      metrics: figures({ earnings_cents: 15000, earnings_net_cents: 12000, fans_who_spent: 2, fans_counted: 4, claimers: 4 }) }),
    trial({ of_trial_id: 9002, name: "Fresh link", claim_counts: 1 }),
  ];
  beforeEach(() => {
    links = LINKS;
    extra = { metrics_updated_at: null, metrics_refreshing: true, sources: ["Reddit", "Twitter"], tags: ["spring"] };
  });
  const FIGS = ["Spend/Claim", "Promo cost", "Earnings", "Fans who spent", "Profit", "AEPS", "ROI"];

  it("shows Infloww's free trial figures in its order, — for a link not read yet or with no cost", async () => {
    mount();
    await screen.findByText("Reddit 7-day");
    const spendHead = screen.getByRole("columnheader", { name: /^Spend\/Claim/ });
    expect(within(spendHead).getByRole("img", {
      name: "Percentage of fans who claimed a free trial that purchased subscriptions, spent on content, or gave tips" })).toBeTruthy();
    expect(FIGS.map((t) => metric("Reddit 7-day", t))).toEqual(["50.00%", "$50", "$120", "2", "$70", "$30", "140.00%"]);
    expect(FIGS.map((t) => metric("Fresh link", t))).toEqual(Array(7).fill("—"));
    expect(screen.queryByRole("columnheader", { name: "CPC" })).toBeNull();
    expect(metric("Reddit 7-day", "Source")).toBe("Reddit");
    expect(metric("Reddit 7-day", "Tag")).toBe("spring");
    expect(document.querySelector("[data-metrics-updated]")?.textContent).toBe("Not read yet · refreshing…");
    fireEvent.click(screen.getByRole("switch", { name: "Show net earnings" }));
    expect(metric("Reddit 7-day", "Earnings")).toBe("$150");
    expect(metric("Reddit 7-day", "ROI")).toBe("200.00%");
  });

  it("filters by Source and Tag", async () => {
    mount();
    await screen.findByText("Fresh link");
    choose(screen.getByRole("combobox", { name: "Source" }), "Reddit");
    expect(screen.queryByText("Fresh link")).toBeNull();
    choose(screen.getByRole("combobox", { name: "Source" }), "Twitter");
    expect(screen.getByText("No data")).toBeTruthy();
    choose(screen.getByRole("combobox", { name: "Source" }), "All sources");
    choose(screen.getByRole("combobox", { name: "Tag" }), "spring");
    expect(screen.queryByText("Fresh link")).toBeNull();
    expect(screen.getByText("Reddit 7-day")).toBeTruthy();
  });

  it("edits Promo cost, Source and Tag in Infloww's dialog and saves them to the relay", async () => {
    mount();
    await screen.findByText("Fresh link");
    fireEvent.click(screen.getByRole("button", { name: "Edit Fresh link" }));
    const dlg = screen.getByRole("dialog", { name: "Edit free trial link" });
    expect((within(dlg).getByLabelText(/^Free trial link name/) as HTMLInputElement).disabled).toBe(true);
    fireEvent.change(within(dlg).getByLabelText(/^Source/), { target: { value: " Twitter " } });
    fireEvent.change(within(dlg).getByLabelText(/^Promo cost/), { target: { value: "19.9" } });
    fireEvent.change(within(dlg).getByLabelText(/^Tag/), { target: { value: "fall" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/link-meta", {
      account_id: "a1", kind: "trial", of_id: 9002, promo_cost: 19.9, source: "Twitter", tags: ["fall"],
      list_id: null, list_name: null,
    }, { cellAccountId: "a1" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("opens Details under the row on the relay's fans read, with the row's claim count", async () => {
    mount();
    await screen.findByText("Fresh link");
    fireEvent.click(within(rowOf("Fresh link")).getByRole("button", { name: "Details" }));
    await waitFor(() => expect(get).toHaveBeenCalledWith("/admin/link-metrics/fans?account_id=a1&kind=trial&of_id=9002&count=1"));
    expect(within(rowOf("Fresh link")).getByRole("button", { name: "Hide" })).toBeTruthy();
  });

  it("deletes from the dots menu, labelled as ours, behind a confirm; an OnlyFans-only link can't be deleted", async () => {
    mount();
    await screen.findByText("Fresh link");
    fireEvent.click(screen.getByRole("button", { name: "More actions for Fresh link" }));
    expect((screen.getByRole("menuitem", { name: /Delete/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "More actions for Fresh link" }));
    fireEvent.click(screen.getByRole("button", { name: "More actions for Reddit 7-day" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Delete/ }));
    const dlg = screen.getByRole("dialog", { name: "Delete free trial link, Reddit 7-day?" });
    fireEvent.click(within(dlg).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("/admin/trial-links/7", { cellAccountId: "a1" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("batch edits the picked links: only the fields filled in are sent, no List", async () => {
    links = [trial({ of_trial_id: 9002, name: "Fresh link" }), trial({ of_trial_id: 9003, name: "Old link" }),
      trial({ id: 5, of_trial_id: null, name: "Unlinked" })];
    mount();
    await screen.findByText("Fresh link");
    const batch = screen.getByRole("button", { name: "Batch edit" });
    expect((batch as HTMLButtonElement).disabled).toBe(true);
    expect((within(rowOf("Unlinked")).getByRole("checkbox") as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: "Select all" }));
    fireEvent.click(within(rowOf("Old link")).getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Batch edit (1)" }));
    const dlg = screen.getByRole("dialog", { name: "Batch edit" });
    expect(within(dlg).queryByLabelText(/^List/)).toBeNull();
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    expect(within(dlg).getByRole("alert").textContent).toBe("Fill in Source, Promo cost or Tag");
    fireEvent.change(within(dlg).getByLabelText(/^Source/), { target: { value: " Reddit " } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/link-meta/batch", {
      account_id: "a1", kind: "trial", of_ids: [9002], source: "Reddit",
    }, { cellAccountId: "a1" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect((screen.getByRole("button", { name: "Batch edit" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("offers Share links to the owner: a table of the Creator's share links and a Create pop-up", async () => {
    links = [trial({ of_trial_id: 9002, name: "Fresh link" })];
    mount();
    await screen.findByText("Fresh link");
    get.mockImplementation((path: string) => path.startsWith("/admin/link-shares")
      ? Promise.resolve({ shares: [], limit: 50 })
      : Promise.resolve({ links, of_available: true }));
    fireEvent.click(screen.getByRole("tab", { name: "Share links" }));
    await waitFor(() => expect(get).toHaveBeenCalledWith("/admin/link-shares?account_id=a1&kind=trial"));
    fireEvent.click(await screen.findByRole("button", { name: "Create share link" }));
    const dlg = screen.getByRole("dialog", { name: "Create share link" });
    fireEvent.change(within(dlg).getByLabelText("Name"), { target: { value: "For Bob" } });
    fireEvent.click(within(dlg).getByRole("checkbox", { name: "Fresh link" }));
    fireEvent.click(within(dlg).getByRole("switch", { name: "Include earnings" }));
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/link-shares", {
      account_id: "a1", kind: "trial", name: "For Bob", of_ids: [9002], include_earnings: true,
    }, { cellAccountId: "a1" }));
  });
});

describe("TrialLinksTab copy names the Creator's platform", () => {
  const unreachable = (p: string) => unreachableText(p, "showing saved links only.");
  it.each<[string, (p: string) => string, Platform, string]>([
    ["unreachable", unreachable, "onlyfans", "OnlyFans not reachable — showing saved links only."],
    ["unreachable", unreachable, "privacy", "privacy.com.br not reachable — showing saved links only."],
    ["metrics title", metricsTitle, "onlyfans",
      "Earnings and Fans who spent: the claimers OnlyFans lists under each link, with their spend in our ledger since they claimed. Read again when over an hour old."],
    ["metrics title", metricsTitle, "privacy",
      "Earnings and Fans who spent: the claimers privacy.com.br lists under each link, with their spend in our ledger since they claimed. Read again when over an hour old."],
    ["refresh title", refreshTitle, "onlyfans", `${EXTRA_LABEL}: read OnlyFans again`],
    ["refresh title", refreshTitle, "privacy", `${EXTRA_LABEL}: read privacy.com.br again`],
    ["delete confirm", deleteBody, "onlyfans",
      "The link is deleted on OnlyFans and can no longer be claimed. This action cannot be undone."],
    ["delete confirm", deleteBody, "privacy",
      "The link is deleted on privacy.com.br and can no longer be claimed. This action cannot be undone."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});

describe("TrialLinksTab Dashboard", () => {
  const cardValue = (label: string) => {
    const li = screen.getByText(label).closest("li");
    expect(li, `stat card ${label}`).toBeTruthy();
    return li!.querySelector("p")?.textContent ?? li!.textContent;
  };

  const MIXED = [
    trial({
      of_trial_id: 9001, name: "Active Reddit", status: "active", claim_counts: 4, promo_cost_cents: 5000,
      link_source: "Reddit", tags: ["spring"],
      metrics: figures({ earnings_cents: 15000, earnings_net_cents: 12000, fans_who_spent: 2, fans_counted: 4, claimers: 4 }),
    }),
    trial({
      of_trial_id: 9002, name: "Spent Twitter", status: "finished", claim_counts: 6, promo_cost_cents: 5000,
      link_source: "Twitter", tags: ["fall"],
      metrics: figures({ earnings_cents: 25000, earnings_net_cents: 20000, fans_who_spent: 3, fans_counted: 6, claimers: 6 }),
    }),
  ];

  beforeEach(() => {
    links = MIXED;
    extra = { sources: ["Reddit", "Twitter"], tags: ["spring", "fall"] };
  });

  it("renders KPI cards and updates with Show deactivated links, Show net earnings, Source, and Tag filters", async () => {
    mount();
    await screen.findByText("Active Reddit");
    fireEvent.click(screen.getByRole("tab", { name: "Dashboard" }));

    expect(cardValue("Total claims")).toContain("4");
    expect(cardValue("Spend/Claim")).toContain("50.00%");
    expect(cardValue("Total earnings")).toContain("$120");
    expect(cardValue("Total promo cost")).toContain("$50");
    expect(cardValue("Avg ROI")).toContain("140.00%");

    fireEvent.click(screen.getByRole("switch", { name: "Show deactivated links" }));
    expect(cardValue("Total claims")).toContain("10");
    expect(cardValue("Spend/Claim")).toContain("50.00%");
    expect(cardValue("Total earnings")).toContain("$320");
    expect(cardValue("Total promo cost")).toContain("$100");
    expect(cardValue("Avg ROI")).toContain("220.00%");

    fireEvent.click(screen.getByRole("switch", { name: "Show net earnings" }));
    expect(cardValue("Total earnings")).toContain("$400");
    expect(cardValue("Avg ROI")).toContain("300.00%");

    choose(screen.getByRole("combobox", { name: "Source" }), "Twitter");
    expect(cardValue("Total claims")).toContain("6");
    expect(cardValue("Total earnings")).toContain("$250");
    expect(cardValue("Avg ROI")).toContain("400.00%");

    choose(screen.getByRole("combobox", { name: "Source" }), "All sources");
    choose(screen.getByRole("combobox", { name: "Tag" }), "spring");
    expect(cardValue("Total claims")).toContain("4");
    expect(cardValue("Total earnings")).toContain("$150");
  });

  it("shows dashes and unreachable notice when OnlyFans is unavailable", async () => {
    extra = { of_available: false, sources: ["Reddit"], tags: ["spring"] };
    mount();
    await screen.findByText("Active Reddit");
    fireEvent.click(screen.getByRole("tab", { name: "Dashboard" }));
    expect(screen.getByText(/OnlyFans not reachable/)).toBeTruthy();
    expect(cardValue("Total claims")).toContain("—");
    expect(cardValue("Spend/Claim")).toContain("—");
    expect(cardValue("Total earnings")).toContain("—");
    expect(cardValue("Avg ROI")).toContain("—");
  });
});
