import { lastReadText, partialHint } from "@/components/growth/TrackingLinksList";
import { PRE_LEDGER_HINT } from "@/components/growth/linkMetrics";
import { LIFETIME_TIP } from "@/components/growth/TrackingLinkDetails";
import { partialTitle } from "@/components/growth/TrackingDashboard";
import { listHelp, promoCostNote } from "@/components/growth/LinkMetaFields";
import { shareFiguresNote } from "@/components/growth/ShareLinksPanel";
import { unreachableText } from "@/components/growth/LinksListFrame";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { ChatterFlatAccountDTO, ChatterMeDTO } from "@/contexts/ChatterContext";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  };
});
const session = vi.hoisted(() => ({ chatter: null as ChatterMeDTO | null }));
vi.mock("@/contexts/UserContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/UserContext")>()),
  useUser: () => ({ user: session.chatter ? null : { user_id: "owner-1" } }),
}));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));
vi.mock("@/contexts/ChatterContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/ChatterContext")>()),
  useChatter: () => ({ chatter: session.chatter }),
}));
vi.mock("@/lib/chatterAccounts", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/chatterAccounts")>();
  return {
    ...mod,
    chatterAccountsQuery: {
      ...mod.chatterAccountsQuery,
      queryFn: async (): Promise<ChatterFlatAccountDTO[]> => [
        { account_id: "1000001", nickname: "Creator A", color: null, owner_id: "owner-1", owner_username: "Owner", in_reports: true, is_active: true },
      ],
    },
  };
});

import { TrackingLinksPage } from "@/components/growth/TrackingLinksTab";
import { RedirectLinksPage } from "@/components/growth/RedirectLinksPanel";
import { SmartListsPage } from "@/components/growth/SmartListsTab";
import { relay, RelayError } from "@/lib/relay";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { renderWithProviders } from "@/test-utils";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const relayPut = relay.put as unknown as Mock;
const relayDelete = relay.delete as unknown as Mock;


const CAPTURE = readFileSync(
  resolve(__dirname, "../../../docs/infloww-layouts/growth-tracking-links.md"),
  "utf8",
);

function expectInCapture(id: string, label: string) {
  const row = CAPTURE.split("\n").find((l) => l.startsWith(`| ${id} |`));
  expect(row, `capture row ${id}`).toBeTruthy();
  expect(row, `capture row ${id} holds "${label}"`).toContain(label);
}

function expectBefore(a: Element, b: Element) {
  expect(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
}


const A = { id: "1000001", nickname: "Creator A", has_session: true };
const B = { id: "1000002", nickname: "Creator B", has_session: true };

const LINK = (over: Record<string, unknown>) => ({
  id: 1, code: 11, name: "Link one", url: "https://example.test/c11", url_verified: false,
  clicks: 0, subscribers: 0, created_at: null, end_date: null, is_deleted: false, source: "onlyfans", ...over,
});
const LINKS = [
  LINK({ id: 1, code: 11, name: "Link one", clicks: 200, subscribers: 25, created_at: "2026-03-14T12:00:00Z" }),
  LINK({ id: 2, code: 12, name: "Link two", clicks: 0, subscribers: 0, created_at: null }),
];

let ofResult: { links: unknown[]; username: string | null; url_verified: boolean; of_available: boolean };
let earnings: { available: boolean; links: unknown[]; pending?: number; coverage?: { since: string | null; incomplete: boolean } };
let fansResult: unknown;
let lifetimeResult: unknown;
let reportTz: string | null;
let fanLists: unknown[];
let deniedActions: string[];
let redirectSummary: unknown;
let analyticsCountry: Array<{ key: string; clicks: number }>;
function analyticsFor(days: number) {
  const series = Array.from({ length: days }, (_, i) => ({
    day: `2026-${String(Math.floor(i / 28) + 8).padStart(2, "0")}-${String((i % 28) + 1).padStart(2, "0")}`,
    clicks: i === days - 1 ? 3 : 0,
  }));
  return {
    tz: "Asia/Kolkata", from: series[0].day, to: series[days - 1].day, days, series,
    totals: { clicks: 3, verified_clicks: 1 },
    opened_in: [{ key: "instagram", clicks: 2 }, { key: "", clicks: 1 }],
    came_from: [{ key: "instagram", clicks: 2 }, { key: "", clicks: 1 }],
    country: analyticsCountry,
  };
}

beforeEach(() => {
  session.chatter = null;
  deniedActions = [];
  redirectSummary = {
    tz: "Asia/Kolkata", today: "2026-11-11", clicks: { today: 2, d7: 3, d30: 1210 },
    top: { id: 7, name: "Top redirect", clicks: 1210 }, spark: { "7": [0, 0, 1, 0, 0, 0, 2] }, verified_clicks: 1,
  };
  analyticsCountry = [{ key: "XX", clicks: 3 }];
  ofResult = { links: LINKS, username: "creator_a", url_verified: false, of_available: true };
  earnings = { available: false, links: [] };
  fansResult = { fans: [] };
  lifetimeResult = { fans: {}, as_of: null };
  reportTz = "Asia/Kolkata";
  fanLists = [
    { id: 900002, name: "Whales", type: "custom" },
    { id: "fans", name: "Fans", type: "build-in" },
    { id: 900001, name: "VIP", type: "custom" },
  ];
  for (const m of [relayGet, relayPost, relayPut, relayDelete]) m.mockReset();
  relayGet.mockImplementation((path: string) => {
    const p = String(path);
    if (p === "/admin/accounts") return Promise.resolve({ accounts: [A, B], active_account_id: null });
    if (p === "/admin/settings/applied") {
      return Promise.resolve({
        preferences: { tz: null, report_tz: reportTz, week_start: "monday" },
        messaging: { ai_translation: true },
        permissions: { enforced: false, pages: null, scope: "all", denied_actions: deniedActions },
      });
    }
    if (p.startsWith("/api/of/v2/lists")) return Promise.resolve({ list: fanLists });
    if (p.startsWith("/admin/of-tracking-links/earnings")) return Promise.resolve(earnings);
    if (/^\/admin\/of-tracking-links\/\d+\/fans/.test(p)) return Promise.resolve(fansResult);
    if (/^\/admin\/of-tracking-links\/\d+\/lifetime/.test(p)) return Promise.resolve(lifetimeResult);
    if (p.startsWith("/admin/of-tracking-links")) return Promise.resolve(ofResult);
    if (p.startsWith("/admin/tracking-links/summary")) return Promise.resolve(redirectSummary);
    const an = /^\/admin\/tracking-links\/\d+\/analytics\?.*days=(\d+)/.exec(p);
    if (an) return Promise.resolve(analyticsFor(Number(an[1])));
    if (p.startsWith("/admin/tracking-links")) {
      return Promise.resolve({
        links: [{ id: 7, name: "Redirect one", slug: "r1", path: "/t/r1", target_url: "https://example.test/", click_count: 3, bot_check: true }],
      });
    }
    return Promise.resolve({});
  });
  relayPost.mockResolvedValue({});
  relayPut.mockResolvedValue({});
  relayDelete.mockResolvedValue({});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

async function mount() {
  renderWithProviders(<TrackingLinksPage />);
  await waitFor(() => expect(screen.getByText("Link one")).toBeTruthy());
}

function mountRedirects(): HTMLElement {
  return renderWithProviders(<RedirectLinksPage />).container;
}

function fanRow(id: number, name: string, c: Record<string, number>, over: Record<string, unknown> = {}) {
  const keys = ["subs", "posts", "messages", "streams", "tips", "other"];
  const row: Record<string, unknown> = { fan_id: id, name, username: `u${id}`, net_missing_count: 0, also_claimed_by: [] };
  for (const k of keys) { row[`${k}_cents`] = c[k] ?? 0; row[`${k}_net_cents`] = Math.round((c[k] ?? 0) * 0.8); }
  row.total_cents = keys.reduce((t, k) => t + (c[k] ?? 0), 0);
  row.total_net_cents = keys.reduce((t, k) => t + Math.round((c[k] ?? 0) * 0.8), 0);
  return { ...row, ...over };
}

function table(): HTMLTableElement {
  return screen.getByRole("table", { name: "Links list" }) as HTMLTableElement;
}

function headers(): string[] {
  return within(table()).getAllByRole("columnheader").map((th) => th.textContent?.trim() ?? "");
}

function cell(name: string, title: string): HTMLElement {
  const i = headers().indexOf(title);
  expect(i, `column ${title}`).toBeGreaterThanOrEqual(0);
  const row = within(table()).getByText(name).closest("tr") as HTMLElement;
  return within(row).getAllByRole("cell")[i];
}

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

const COLUMNS: Array<{ id: string; title: string }> = [
  { id: "growth-tracking-links#37", title: "Tracking link" },
  { id: "growth-tracking-links#38", title: "Date created" },
  { id: "growth-tracking-links#39", title: "Clicks" },
  { id: "growth-tracking-links#40", title: "Subs" },
  { id: "growth-tracking-links#41", title: "Subscription CVR" },
  { id: "growth-tracking-links#56", title: "Actions" },
];

const NO_DATA_COLUMNS: Array<{ id: string; title: string }> = [
  { id: "growth-tracking-links#42", title: "Promo cost" },
  { id: "growth-tracking-links#43", title: "Earnings" },
  { id: "growth-tracking-links#44", title: "Fans who spent" },
  { id: "growth-tracking-links#45", title: "Spending CVR" },
  { id: "growth-tracking-links#46", title: "Profit" },
  { id: "growth-tracking-links#47", title: "CPC" },
  { id: "growth-tracking-links#48", title: "EPC" },
  { id: "growth-tracking-links#49", title: "CPS" },
  { id: "growth-tracking-links#50", title: "AEPS" },
  { id: "growth-tracking-links#51", title: "ROI" },
  { id: "growth-tracking-links#52", title: "Source" },
  { id: "growth-tracking-links#53", title: "Tag" },
  { id: "growth-tracking-links#54", title: "List" },
  { id: "growth-tracking-links#55", title: "Last updated" },
];

describe("Tracking links, in the capture's order", () => {
  it("shows the tabs, the tip, the filter bar and the create button in order, each label in the capture", async () => {
    await mount();
    const items = [
      { id: "growth-tracking-links#10", label: "Links list", el: screen.getByRole("tab", { name: "Links list" }) },
      { id: "growth-tracking-links#10", label: "Dashboard", el: screen.getByRole("tab", { name: "Dashboard" }) },
      {
        id: "growth-tracking-links#14",
        label: "Each fan's spending is always attributed to the last free trial link, tracking link or promotion campaign that has been clicked by the fan.",
        el: screen.getByText(/^Each fan's spending is always attributed/),
      },
      { id: "growth-tracking-links#15", label: "Learn more", el: screen.getByRole("button", { name: "Learn more" }) },
      { id: "growth-tracking-links#17", label: "Creator", el: screen.getByRole("combobox", { name: "Creator" }) },
      { id: "growth-tracking-links#18", label: "link name", el: screen.getByPlaceholderText("Search tracking link name") },
      { id: "growth-tracking-links#19", label: "Source", el: screen.getByRole("combobox", { name: "Source" }) },
      { id: "growth-tracking-links#20", label: "Tag", el: screen.getByRole("combobox", { name: "Tag" }) },
      { id: "growth-tracking-links#21", label: "Date created", el: screen.getByRole("group", { name: "Date created" }) },
      { id: "growth-tracking-links#24", label: "Show deactivated links", el: screen.getByRole("switch", { name: "Show deactivated links" }) },
      { id: "growth-tracking-links#27", label: "Create tracking link", el: screen.getByRole("button", { name: "Create tracking link" }) },
      { id: "growth-tracking-links#28", label: "Export", el: screen.getByRole("button", { name: "Export" }) },
      { id: "growth-tracking-links#34", label: "Table", el: table() },
    ];
    for (const it of items) expectInCapture(it.id, it.label);
    const createBtn = screen.getByRole("button", { name: "Create tracking link" });
    expect(createBtn.querySelector("svg")).toBeNull();
    expect(screen.getByRole("button", { name: "Batch edit" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Export" })).toBeTruthy();
    for (let i = 1; i < items.length; i++) expectBefore(items[i - 1].el, items[i].el);
  });

  it("opens on Links list, with Share links (#11) third for the owner; Redirect links and Bio pages are pages of their own", async () => {
    await mount();
    expect(screen.getByRole("tab", { name: "Links list" }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tab", { name: "Links list" }).getAttribute("title")).toBeNull();
    expect(screen.getByRole("tab", { name: "Dashboard" }).getAttribute("aria-selected")).toBe("false");
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Links list", "Dashboard", "Share links"]);
    expect(tabs.map((t) => within(t).queryByTitle(EXTRA_LABEL) !== null)).toEqual([false, false, false]);
  });

  it("gives a chatter Links list and Dashboard: Share links is the owner's", async () => {
    session.chatter = { chatter_id: "chatter-1", username: "helper", display_name: "Helper", color: null, owners: [] };
    renderWithProviders(<TrackingLinksPage />);
    await waitFor(() => expect(screen.getAllByRole("tab").length).toBe(2));
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Links list", "Dashboard"]);
  });

  it("shows a selection column, then only the capture's columns that have data, in its order", async () => {
    await mount();
    const got = headers();
    expect(got[0]).toBe("");
    expect(got.slice(1)).toEqual(COLUMNS.map((c) => c.title));
    for (const c of COLUMNS) expectInCapture(c.id, `"${c.title}"`);
  });

  it("draws none of the columns with no data behind them, so the table does not run past Promo cost", async () => {
    await mount();
    for (const c of NO_DATA_COLUMNS) {
      expectInCapture(c.id, `"${c.title}"`);
      expect(headers(), c.title).not.toContain(c.title);
    }
    for (const td of within(table()).getAllByRole("cell")) expect(td.getAttribute("title")).not.toBe("not wired");
  });

  it("does not draw \"Show net earnings\" while no earnings column has data", async () => {
    await mount();
    expectInCapture("growth-tracking-links#25", "Show net earnings");
    expect(screen.queryByRole("switch", { name: "Show net earnings" })).toBeNull();
  });

  it("wires the Attribution Learn more button to a real tip instead of a disabled button", async () => {
    await mount();
    const btn = screen.getByRole("button", { name: "Learn more" });
    expect(btn).toBeEnabled();
    expect(btn.getAttribute("title")).not.toBe("not wired");
    fireEvent.click(btn);
    expect(screen.getByText(/most recent free trial link/i)).toBeTruthy();
  });
});

describe("Links list rows from the OnlyFans read", () => {
  it("fills name, date created, clicks, subs and Subscription CVR from the read", async () => {
    await mount();
    expect(cell("Link one", "Clicks").textContent).toBe("200");
    expect(cell("Link one", "Subs").textContent).toBe("25");
    expect(cell("Link one", "Subscription CVR").textContent).toBe("12.50%");
    expect(cell("Link one", "Date created").textContent).toMatch(/2026/);
    expect(cell("Link one", "Date created").textContent).not.toMatch(/:/);
    expect(within(cell("Link one", "Tracking link")).getByRole("button", { name: "Copy link" })).toBeTruthy();
  });

  it("shows — for CVR when a link has no clicks, and for a missing date", async () => {
    await mount();
    expect(cell("Link two", "Subscription CVR").textContent).toBe("—");
    expect(cell("Link two", "Date created").textContent).toBe("—");
  });

  it("prints Clicks and Subs with the bundle's thousands commas", async () => {
    ofResult.links = [LINK({ id: 1, name: "Link one", clicks: 1234567, subscribers: 4321 })];
    await mount();
    expect(cell("Link one", "Clicks").textContent).toBe("1,234,567");
    expect(cell("Link one", "Subs").textContent).toBe("4,321");
  });

  it("filters the rows by the search on the link name", async () => {
    await mount();
    fireEvent.change(screen.getByPlaceholderText("Search tracking link name"), { target: { value: "two" } });
    expect(within(table()).queryByText("Link one")).toBeNull();
    expect(within(table()).getByText("Link two")).toBeTruthy();
  });

  it("shows the capture's \"No data\" when there are no links", async () => {
    ofResult = { ...ofResult, links: [] };
    renderWithProviders(<TrackingLinksPage />);
    expectInCapture("growth-tracking-links#65", "No data");
    await waitFor(() => expect(within(table()).getByText("No data")).toBeTruthy());
  });
});

function openEditor(): HTMLElement {
  fireEvent.click(screen.getByRole("button", { name: "Create tracking link" }));
  return screen.getByRole("dialog", { name: "Create tracking link" });
}

describe("the Create tracking link pop-up", () => {
  it("is not inline: the filter bar has no name field until the button opens the pop-up", async () => {
    await mount();
    expect(screen.queryByRole("textbox", { name: "Tracking link name" })).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
    openEditor();
    expect(screen.getByRole("textbox", { name: "Tracking link name" })).toBeTruthy();
  });

  it("shows the capture's title, fields and button in its order, each label in the capture", async () => {
    await mount();
    const dlg = openEditor();
    const items = [
      { id: "growth-tracking-links#69", label: "tracking link", el: within(dlg).getByRole("heading", { name: "Create tracking link" }) },
      { id: "growth-tracking-links#70", label: "Tracking link name", el: within(dlg).getByText("Tracking link name") },
      { id: "growth-tracking-links#71", label: "Source", el: within(dlg).getByText("Source") },
      { id: "growth-tracking-links#72", label: "Promo cost", el: within(dlg).getByText(/^Promo cost/) },
      { id: "growth-tracking-links#73", label: "Tag ", el: within(dlg).getByText(/^Tag/) },
      { id: "growth-tracking-links#73", label: "List ", el: within(dlg).getByText(/^List/) },
      { id: "growth-tracking-links#75", label: "Save", el: within(dlg).getByRole("button", { name: "Save" }) },
    ];
    for (const it of items) expectInCapture(it.id, it.label);
    expectInCapture("growth-tracking-links#69", "Create");
    for (let i = 1; i < items.length; i++) expectBefore(items[i - 1].el, items[i].el);
    expectInCapture("growth-tracking-links#72", "Optional");
    expect(within(dlg).getAllByText("Optional")).toHaveLength(4);
    expectInCapture("growth-tracking-links#70", "`maxLength:100`");
    expect(within(dlg).getByRole("textbox", { name: "Tracking link name" }).getAttribute("maxlength")).toBe("100");
    expectInCapture("growth-tracking-links#72", "maxLength:11");
    expect(within(dlg).getByRole("textbox", { name: "Promo cost Optional" }).getAttribute("maxlength")).toBe("11");
  });

  it("creates the link through the existing write, for the Creator the filter picked, and closes", async () => {
    await mount();
    choose(screen.getByRole("combobox", { name: "Creator" }), /Creator B$/);
    const dlg = openEditor();
    fireEvent.change(within(dlg).getByRole("textbox", { name: "Tracking link name" }), { target: { value: "New link" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(relayPost).toHaveBeenCalledWith("/admin/of-tracking-links", { account_id: B.id, name: "New link" }, { cellAccountId: "1000002" }),
    );
    expect(relayPost).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("says the capture's required-field words for an empty name and calls nothing", async () => {
    await mount();
    const dlg = openEditor();
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    expectInCapture("growth-tracking-links#70", "This is a required field");
    expect(within(dlg).getByText("This is a required field")).toBeTruthy();
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("refuses a name a live link already has, in the bundle's words, and calls nothing", async () => {
    await mount();
    const dlg = openEditor();
    fireEvent.change(within(dlg).getByRole("textbox", { name: "Tracking link name" }), { target: { value: "Link one" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    expect(within(dlg).getByText("This link name already exists. Enter a different one")).toBeTruthy();
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("sends Source, Promo cost, Tag and List with the name, in one request, and closes", async () => {
    await mount();
    const dlg = openEditor();
    fireEvent.change(within(dlg).getByRole("textbox", { name: "Tracking link name" }), { target: { value: "Reddit May" } });
    const fields = [
      within(dlg).getByRole("combobox", { name: "Source Optional" }),
      within(dlg).getByRole("textbox", { name: "Promo cost Optional" }),
      within(dlg).getByRole("combobox", { name: "Tag Optional" }),
      within(dlg).getByRole("combobox", { name: "List Optional" }),
    ];
    for (const el of fields) {
      expect((el as HTMLInputElement).disabled, el.outerHTML).toBe(false);
      expect(el.getAttribute("title")).toBeNull();
    }
    fireEvent.change(fields[0], { target: { value: " Reddit " } });
    fireEvent.change(fields[1], { target: { value: "40" } });
    fireEvent.change(fields[2], { target: { value: "may" } });
    fireEvent.keyDown(fields[2], { key: "Enter" });
    const list = fields[3];
    await waitFor(() => expect(list.textContent).not.toMatch(/Loading/));
    expect(optionsOf(list)).toEqual(["None", "VIP", "Whales"]);
    choose(list, "Whales");
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith("/admin/of-tracking-links", {
      account_id: A.id, name: "Reddit May", promo_cost: 40, source: "Reddit", tags: ["may"], list_id: "900002",
      list_name: "Whales",
    }, { cellAccountId: "1000001" }));
    expect(relayPost).toHaveBeenCalledTimes(1);
    expect(relayPut).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("refuses a promo cost that is not an amount, and calls nothing", async () => {
    await mount();
    const dlg = openEditor();
    fireEvent.change(within(dlg).getByRole("textbox", { name: "Tracking link name" }), { target: { value: "New link" } });
    fireEvent.change(within(dlg).getByRole("textbox", { name: "Promo cost Optional" }), { target: { value: "12.345" } });
    expect(within(dlg).getByText(/Enter an amount/)).toBeTruthy();
    expect((within(dlg).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("says the fields were not saved when OnlyFans' reply carries no id, and keeps the pop-up open", async () => {
    relayPost.mockResolvedValue({ id: null, name: "Lost", meta_saved: false });
    await mount();
    const dlg = openEditor();
    fireEvent.change(within(dlg).getByRole("textbox", { name: "Tracking link name" }), { target: { value: "Lost" } });
    fireEvent.change(within(dlg).getByRole("combobox", { name: "Source Optional" }), { target: { value: "X" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    expect((await within(dlg).findByRole("alert")).textContent)
      .toBe("Link created; Source, Promo cost, Tag and List weren't saved. Use Edit.");
    expect(relayPost).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("closes on Cancel and calls nothing", async () => {
    await mount();
    const dlg = openEditor();
    fireEvent.change(within(dlg).getByRole("textbox", { name: "Tracking link name" }), { target: { value: "New link" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(within(openEditor()).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(relayPost).not.toHaveBeenCalled();
  });
});

function actions(name: string): HTMLElement {
  return cell(name, "Actions");
}

describe("the row Actions", () => {
  it("are the capture's Details, Edit and dots menu, in its order", async () => {
    await mount();
    for (const label of ["\"Details\"", "\"Edit\"", "`DotsVerticalLine` menu"]) expectInCapture("growth-tracking-links#62", label);
    const btns = within(actions("Link one")).getAllByRole("button");
    expect(btns.map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual([
      "Details", "Edit Link one", "More actions for Link one",
    ]);
    const openLink = within(actions("Link one")).getByRole("link", { name: "Open Link one" });
    expect(openLink.getAttribute("href")).toBe("https://example.test/c11");
    expect(openLink.getAttribute("target")).toBe("_blank");
    expect(openLink.getAttribute("rel")).toBe("noreferrer");
    expect((btns[0] as HTMLButtonElement).disabled).toBe(false);
    expect((btns[1] as HTMLButtonElement).disabled).toBe(false);
    expect((btns[2] as HTMLButtonElement).disabled).toBe(false);
  });

  function deactivateItem(name: string): HTMLButtonElement {
    fireEvent.click(within(actions(name)).getByRole("button", { name: `More actions for ${name}` }));
    const items = within(screen.getByRole("menu")).getAllByRole("menuitem");
    expect(items.map((i) => i.textContent)).toEqual(["Deactivate"]);
    return items[0] as HTMLButtonElement;
  }

  it("asks the bundle's confirm on Deactivate, then deletes the link on OnlyFans", async () => {
    await mount();
    expectInCapture("growth-tracking-links#62", "\"Deactivate\"");
    const confirmSpy = vi.spyOn(window, "confirm");
    const item = deactivateItem("Link one");
    expect(item.disabled).toBe(false);
    fireEvent.click(item);
    expect(screen.queryByRole("menu")).toBeNull();
    expectInCapture("growth-tracking-links#64", "`Deactivate link, ${Mt}?`");
    expectInCapture("growth-tracking-links#64", "This action is permanent");
    const dlg = screen.getByRole("dialog", { name: "Deactivate link, Link one?" });
    expect(dlg.textContent).toContain(
      "Data from the tracking link is no longer tracked when the link is deactivated. This action is permanent and cannot be undone.",
    );
    expect(relayDelete).not.toHaveBeenCalled();
    fireEvent.click(within(dlg).getByRole("button", { name: "Deactivate" }));
    await waitFor(() => expect(relayDelete).toHaveBeenCalledWith(`/admin/of-tracking-links/1?account_id=${A.id}`));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(confirmSpy).not.toHaveBeenCalled();
  });

  it("deactivates nothing when the confirm is cancelled", async () => {
    await mount();
    fireEvent.click(deactivateItem("Link one"));
    fireEvent.click(within(screen.getByRole("dialog", { name: /^Deactivate link/ })).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(relayDelete).not.toHaveBeenCalled();
  });

  it("keeps the confirm open with the bundle's words when the delete fails", async () => {
    relayDelete.mockRejectedValue(new Error("502"));
    await mount();
    fireEvent.click(deactivateItem("Link one"));
    const dlg = screen.getByRole("dialog", { name: /^Deactivate link/ });
    fireEvent.click(within(dlg).getByRole("button", { name: "Deactivate" }));
    await waitFor(() => expect(within(dlg).getByText("Unable to deactivate tracking link. Try again later")).toBeTruthy());
  });
});

describe("deactivated links", () => {
  beforeEach(() => {
    ofResult.links = [
      ...LINKS,
      LINK({ id: 3, code: 13, name: "Old link", clicks: 9, subscribers: 2, is_deleted: true, end_date: "2026-09-21 03:01:31" }),
    ];
  });

  it("hides them until \"Show deactivated links\" is on, then shows them with the bundle's chip and no copy", async () => {
    await mount();
    const sw = screen.getByRole("switch", { name: "Show deactivated links" }) as HTMLButtonElement;
    expect(sw.disabled).toBe(false);
    expect(sw.getAttribute("aria-checked")).toBe("false");
    expect(within(table()).queryByText("Old link")).toBeNull();
    fireEvent.click(sw);
    expect(sw.getAttribute("aria-checked")).toBe("true");
    const name = cell("Old link", "Tracking link");
    expectInCapture("growth-tracking-links#58", "the \"Deactivated\" chip");
    expect(within(name).getByText("Deactivated")).toBeTruthy();
    expect(within(name).queryByRole("button", { name: "Copy link" })).toBeNull();
    expect(within(actions("Old link")).queryByRole("link", { name: "Open Old link" })).toBeNull();
    expect(cell("Old link", "Clicks").textContent).toBe("9");
    expect(within(cell("Link one", "Tracking link")).queryByText("Deactivated")).toBeNull();
    fireEvent.click(sw);
    expect(within(table()).queryByText("Old link")).toBeNull();
  });

  it("disables Deactivate on a deactivated link", async () => {
    await mount();
    fireEvent.click(screen.getByRole("switch", { name: "Show deactivated links" }));
    expect(deactivateItemOf("Old link").disabled).toBe(true);
  });

  it("leaves them out of the Dashboard totals", async () => {
    renderWithProviders(<TrackingLinksPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Dashboard" }));
    const panel = screen.getByRole("tabpanel", { name: "Dashboard" });
    const card = within(panel).getByText("Total clicks").closest('[role="group"]') as HTMLElement;
    await waitFor(() => expect(card.lastElementChild?.textContent).toBe("200"));
  });
});

function deactivateItemOf(name: string): HTMLButtonElement {
  fireEvent.click(within(actions(name)).getByRole("button", { name: `More actions for ${name}` }));
  return within(screen.getByRole("menu")).getByRole("menuitem", { name: "Deactivate" }) as HTMLButtonElement;
}

describe("the Date created filter", () => {
  const DAY = 86_400_000;
  const ago = (days: number) => new Date(Date.now() - days * DAY).toISOString();

  it("filters the rows by a typed range on the day created, and leaves out links with no date", async () => {
    await mount();
    const group = screen.getByRole("group", { name: "Date created" });
    fireEvent.change(within(group).getByLabelText("Start date"), { target: { value: "2026-03-01" } });
    fireEvent.change(within(group).getByLabelText("End date"), { target: { value: "2026-03-31" } });
    expect(within(table()).getByText("Link one")).toBeTruthy();
    expect(within(table()).queryByText("Link two")).toBeNull();
    fireEvent.change(within(group).getByLabelText("End date"), { target: { value: "2026-03-13" } });
    expect(within(table()).getByText("No data")).toBeTruthy();
    fireEvent.click(within(group).getByRole("button", { name: "Clear date created" }));
    expect(within(table()).getByText("Link one")).toBeTruthy();
    expect(within(table()).getByText("Link two")).toBeTruthy();
  });

  it("offers the bundle's six presets, and Last 7 days runs from 7 days ago to yesterday", async () => {
    ofResult.links = [
      LINK({ id: 1, name: "Three days old", created_at: ago(3) }),
      LINK({ id: 2, name: "Twenty days old", created_at: ago(20) }),
      LINK({ id: 3, name: "Made today", created_at: new Date().toISOString() }),
    ];
    renderWithProviders(<TrackingLinksPage />);
    await waitFor(() => expect(screen.getByText("Made today")).toBeTruthy());
    const presets = screen.getByRole("combobox", { name: "Date created presets" }) as HTMLSelectElement;
    const labels = Array.from(presets.options).filter((o) => o.value).map((o) => o.textContent);
    expect(labels).toEqual(["Today", "Yesterday", "Last 7 days", "Last 30 days", "Last 6 months", "Last 12 months"]);
    for (const l of labels) expectInCapture("growth-tracking-links#23", `"${l}"`);
    fireEvent.change(presets, { target: { value: "Last 7 days" } });
    expect(presets.value).toBe("Last 7 days");
    expect(within(table()).getByText("Three days old")).toBeTruthy();
    expect(within(table()).queryByText("Twenty days old")).toBeNull();
    expect(within(table()).queryByText("Made today")).toBeNull();
    fireEvent.change(presets, { target: { value: "Last 30 days" } });
    expect(within(table()).getByText("Twenty days old")).toBeTruthy();
    fireEvent.change(presets, { target: { value: "Today" } });
    expect(within(table()).getByText("Made today")).toBeTruthy();
    expect(within(table()).queryByText("Three days old")).toBeNull();
  });
});

describe("Export", () => {
  it("downloads a CSV of the filtered rows, every page, with the columns shown", async () => {
    let blob: Blob | null = null;
    const saved = { create: URL.createObjectURL, revoke: URL.revokeObjectURL };
    URL.createObjectURL = vi.fn((b: Blob) => { blob = b; return "blob:tracking-links"; });
    URL.revokeObjectURL = vi.fn();
    try {
      const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
      ofResult.links = [
        LINK({ id: 1, name: "Big, link", url: "https://example.test/c1", clicks: 1200, subscribers: 30, created_at: "2026-03-14T12:00:00Z" }),
        LINK({ id: 2, name: "Other", url: "https://example.test/c2", clicks: 0, subscribers: 0 }),
      ];
      renderWithProviders(<TrackingLinksPage />);
      await waitFor(() => expect(screen.getByText("Big, link")).toBeTruthy());
      fireEvent.change(screen.getByPlaceholderText("Search tracking link name"), { target: { value: "big" } });
      const btn = screen.getByRole("button", { name: "Export" });
      expect(btn.getAttribute("title")?.startsWith(EXTRA_LABEL)).toBe(true);
      fireEvent.click(btn);
      expect(click).toHaveBeenCalledTimes(1);
      expect(blob!.type).toBe("text/csv;charset=utf-8");
      expect(await blob!.text()).toBe(
        "Tracking link,Link,Date created,Clicks,Subs,Subscription CVR\n" +
        "\"Big, link\",https://example.test/c1,2026-03-14,1200,30,2.50%",
      );
    } finally {
      URL.createObjectURL = saved.create;
      URL.revokeObjectURL = saved.revoke;
    }
  });

  it("is disabled with no rows to export", async () => {
    ofResult = { ...ofResult, links: [] };
    renderWithProviders(<TrackingLinksPage />);
    await waitFor(() => expect(within(table()).getByText("No data")).toBeTruthy());
    expect((screen.getByRole("button", { name: "Export" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("is not offered to a role denied Export CSV", async () => {
    deniedActions = ["/growth/tracking-links#export"];
    renderWithProviders(<TrackingLinksPage />);
    await waitFor(() => expect(screen.getByText("Link one")).toBeTruthy());
    await waitFor(() => expect(screen.queryByRole("button", { name: "Export" })).toBeNull());
  });
});

describe("our notes and extras", () => {
  it("puts the redirect links on their own Redirect links page, with the creator filter; Tracking links has none", async () => {
    await mount();
    expect(screen.queryByRole("region", { name: /Custom redirect links/ })).toBeNull();
    cleanup();
    const panel = mountRedirects();
    expect(within(panel).getByRole("heading", { level: 1, name: "Redirect links" })).toBeTruthy();
    const section = await within(panel).findByRole("region", { name: /Custom redirect links/ });
    expectBefore(within(panel).getByRole("combobox", { name: "Creator" }), section);
    await waitFor(() => expect(within(section).getByText("Redirect one")).toBeTruthy());
  });

  it("shows the redirect links' summary cards and each row's 7-day sparkline from the summary read", async () => {
    const panel = mountRedirects();
    await waitFor(() => expect(within(panel).getByRole("img", { name: "Last 7 days: 0, 0, 1, 0, 0, 0, 2" })).toBeTruthy());
    const value = (k: string) => panel.querySelector(`[data-stat="${k}"] [data-value]`)?.textContent;
    expect([value("today"), value("d7"), value("d30"), value("top")]).toEqual(["2", "3", "1,210", "Top redirect"]);
    expect(panel.querySelector('[data-stat="verified"]')).toBeNull();
    expect(relayGet).toHaveBeenCalledWith(`/admin/tracking-links/summary?account_id=${A.id}`);
  });

  it("opens a link's analytics at 30 days, switches to 7 and 90, and hides Country when every click is XX", async () => {
    const panel = mountRedirects();
    fireEvent.click(await within(panel).findByRole("button", { name: "Analytics" }));
    await waitFor(() => expect(within(panel).getAllByTestId("click-bar")).toHaveLength(30));
    expect(panel.querySelector("[data-stats-header]")?.textContent).toBe("3 clicks · last 30 days");
    const opened = within(panel).getByRole("region", { name: "Opened in" });
    expect(within(opened).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Instagram app267%", "Browser133%"]);
    expect(within(panel).queryByRole("region", { name: "Country" })).toBeNull();
    expect(within(panel).getByText("Countries need Cloudflare in front of this site")).toBeTruthy();
    for (const d of [7, 90]) {
      fireEvent.click(within(panel).getByRole("radio", { name: `${d} d` }));
      await waitFor(() => expect(within(panel).getAllByTestId("click-bar")).toHaveLength(d));
      expect(relayGet).toHaveBeenCalledWith(`/admin/tracking-links/7/analytics?account_id=${A.id}&days=${d}`);
    }
  });

  it("shows the Country breakdown once a click carries a country", async () => {
    analyticsCountry = [{ key: "DE", clicks: 2 }, { key: "XX", clicks: 1 }];
    const panel = mountRedirects();
    fireEvent.click(await within(panel).findByRole("button", { name: "Analytics" }));
    const country = await within(panel).findByRole("region", { name: "Country" });
    expect(within(country).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["🇩🇪 DE267%", "Unknown133%"]);
  });

  async function redirectSection(): Promise<HTMLElement> {
    const section = await within(mountRedirects()).findByRole("region", { name: /Custom redirect links/ });
    await waitFor(() => expect(within(section).getByText("Redirect one")).toBeTruthy());
    return section;
  }

  it("sends the target as typed and shows the relay's 422 detail when it refuses it", async () => {
    const detail = "Target must be a web address, e.g. ofl.ink/name.";
    relayPost.mockRejectedValueOnce(new RelayError(422, { detail }, detail));
    await redirectSection();
    fireEvent.click(screen.getByRole("button", { name: "Create redirect link" }));
    const dlg = screen.getByRole("dialog", { name: "Create redirect link" });
    const [name, target] = within(dlg).getAllByRole("textbox");
    fireEvent.change(name, { target: { value: "Bad" } });
    fireEvent.change(target, { target: { value: "javascript:alert(1)" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(within(dlg).getByRole("alert").textContent).toBe(detail));
    expect(relayPost).toHaveBeenCalledWith("/admin/tracking-links",
      expect.objectContaining({ name: "Bad", target_url: "javascript:alert(1)" }), { cellAccountId: "1000001" });
  });

  it("shows a failed Bot check toggle's error by its row", async () => {
    const relayPatch = relay.patch as unknown as Mock;
    relayPatch.mockReset();
    relayPatch.mockRejectedValueOnce(new RelayError(500, {}, "relay 500"));
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string) => (String(path).startsWith("/admin/tracking-links?")
      ? Promise.resolve({ bot_check_available: true, links: [
        { id: 7, name: "Redirect one", slug: "r1", path: "/t/r1", target_url: "https://example.test/", click_count: 3, bot_check: false },
      ] })
      : base(path)));
    const section = await redirectSection();
    fireEvent.click(within(section).getByRole("checkbox", { name: "Bot check for Redirect one" }));
    await waitFor(() => expect(within(section).getByRole("alert").textContent).toBe("relay 500"));
    expect(relayPatch).toHaveBeenCalledWith("/admin/tracking-links/7", { bot_check: true }, { cellAccountId: "1000001" });
  });

  it("draws no \"Confirm the link once\" note: the URL is built as OnlyFans' own Copy-link builds it", async () => {
    await mount();
    expect(screen.queryByText(/Confirm the link once\./)).toBeNull();
  });

  it("says OnlyFans is not reachable when the read says so", async () => {
    ofResult = { links: [], username: null, url_verified: false, of_available: false };
    renderWithProviders(<TrackingLinksPage />);
    await waitFor(() => expect(screen.getByText(/OnlyFans not reachable/)).toBeTruthy());
  });
});

describe("the Dashboard tab", () => {
  const KPIS = ["Total clicks", "Total subs", "Subscription CVR", "Total earnings", "Avg CPC", "Avg CPS", "Avg ROI"];
  const AVG_KPIS = ["Avg CPC", "Avg CPS", "Avg ROI"];

  async function dashboard(): Promise<HTMLElement> {
    renderWithProviders(<TrackingLinksPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Dashboard" }));
    return screen.getByRole("tabpanel", { name: "Dashboard" });
  }

  function card(panel: HTMLElement, title: string): HTMLElement {
    return within(panel).getByText(title).closest('[role="group"]') as HTMLElement;
  }

  function value(panel: HTMLElement, title: string): string {
    return card(panel, title).lastElementChild?.textContent ?? "";
  }

  it("shows the capture's filters, its seven KPI cards in Performance then Promo cost, then \"Last updated: \"", async () => {
    const panel = await dashboard();
    const items = [
      { id: "growth-tracking-links#80", label: '"Creator"', el: within(panel).getByRole("combobox", { name: "Creator" }) },
      { id: "growth-tracking-links#80", label: '"Source"', el: within(panel).getByRole("combobox", { name: "Source" }) },
      { id: "growth-tracking-links#80", label: '"Tag"', el: within(panel).getByRole("combobox", { name: "Tag" }) },
      ...KPIS.map((t) => ({ id: "growth-tracking-links#77", label: `"${t}"`, el: card(panel, t) })),
      { id: "growth-tracking-links#80", label: '"Last updated: "', el: within(panel).getByText(/^Last updated: /) },
    ];
    for (const it of items) expectInCapture(it.id, it.label);
    for (let i = 1; i < items.length; i++) expectBefore(items[i - 1].el, items[i].el);
    expect(screen.queryByRole("table", { name: "Links list" })).toBeNull();
  });

  it("computes Total clicks, Total subs and the overall Subscription CVR from the read, for the picked Creator", async () => {
    ofResult.links = [
      LINK({ id: 1, name: "Link one", clicks: 1200, subscribers: 300 }),
      LINK({ id: 2, name: "Link two", clicks: 800, subscribers: 100 }),
      LINK({ id: 3, name: "Link three", clicks: 0, subscribers: 0 }),
    ];
    const panel = await dashboard();
    await waitFor(() => expect(value(panel, "Total clicks")).toBe("2,000"));
    expect(value(panel, "Total subs")).toBe("400");
    expect(value(panel, "Subscription CVR")).toBe("20.00%");
    for (const t of ["Total clicks", "Total subs", "Subscription CVR"]) {
      expect(card(panel, t).getAttribute("title"), t).toBeNull();
    }
    expect(relayGet).toHaveBeenCalledWith(`/admin/of-tracking-links?account_id=${A.id}`);
  });

  it("shows — for Subscription CVR when there are no clicks", async () => {
    ofResult.links = [LINK({ id: 1, name: "Link one", clicks: 0, subscribers: 0 })];
    const panel = await dashboard();
    await waitFor(() => expect(value(panel, "Total clicks")).toBe("0"));
    expect(value(panel, "Total subs")).toBe("0");
    expect(value(panel, "Subscription CVR")).toBe("—");
  });

  it("shows — for every total when OnlyFans is not reachable, never a zero", async () => {
    ofResult = { links: [], username: null, url_verified: false, of_available: false };
    const panel = await dashboard();
    await waitFor(() => expect(within(panel).getByText(/OnlyFans not reachable/)).toBeTruthy());
    for (const t of ["Total clicks", "Total subs", "Subscription CVR"]) expect(value(panel, t), t).toBe("—");
  });

  it("says Counting on Total earnings and Avg ROI while the relay still counts links, never a partial sum", async () => {
    ofResult.links = [
      LINK({ id: 1, name: "Link one", clicks: 100, subscribers: 10, promo_cost_cents: 1000 }),
      LINK({ id: 2, name: "Link two", clicks: 100, subscribers: 10, promo_cost_cents: 1000 }),
    ];
    earnings = {
      available: true,
      pending: 1,
      links: [
        { id: 1, earnings_cents: 5000, earnings_net_cents: 4000, fans_who_spent: 1, fans_counted: 3, net_missing_count: 0 },
        { id: 2, earnings_cents: null, earnings_net_cents: null, fans_who_spent: null, fans_counted: null, net_missing_count: 0 },
      ],
    };
    const panel = await dashboard();
    await waitFor(() => expect(value(panel, "Total earnings")).toBe("Counting… 1 link"));
    expect(value(panel, "Avg ROI")).toBe("Counting… 1 link");
    expect(card(panel, "Total earnings").getAttribute("title")).toBeNull();
    expect(value(panel, "Total clicks")).toBe("200");
  });

  it("shows — on Avg CPC, Avg CPS and Avg ROI while no link has a Promo cost, and titles no tile not wired", async () => {
    const panel = await dashboard();
    await waitFor(() => expect(value(panel, "Total clicks")).toBe("200"));
    for (const t of AVG_KPIS) {
      expect(card(panel, t).getAttribute("title"), t).toBeNull();
      expect(value(panel, t), t).toBe("—");
    }
    expect(card(panel, "Total earnings").getAttribute("title")).toBeNull();
    expect(value(panel, "Total earnings")).toBe("—");
    expect(within(panel).queryByRole("switch", { name: "Show net earnings" })).toBeNull();
  });

  it("says when the read landed after \"Last updated: \"", async () => {
    const panel = await dashboard();
    await waitFor(() => expect(value(panel, "Total clicks")).toBe("200"));
    const updated = within(panel).getByText(/^Last updated: /);
    expect(updated.textContent).not.toBe("Last updated: —");
    expect(updated.textContent).toMatch(/\d{4}/);
    expect(updated.getAttribute("title")).toBeNull();
  });

  it("switches the Creator from its own filter, and the totals follow the second Creator's read", async () => {
    const panel = await dashboard();
    await waitFor(() => expect(value(panel, "Total clicks")).toBe("200"));
    relayGet.mockClear();
    ofResult = {
      links: [LINK({ id: 9, name: "Link nine", clicks: 50, subscribers: 5 })],
      username: "creator_b", url_verified: false, of_available: true,
    };
    choose(within(panel).getByRole("combobox", { name: "Creator" }), /Creator B$/);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith(`/admin/of-tracking-links?account_id=${B.id}`));
    const after = screen.getByRole("tabpanel", { name: "Dashboard" });
    await waitFor(() => expect(value(after, "Total clicks")).toBe("50"));
    expect(value(after, "Total subs")).toBe("5");
    expect(value(after, "Subscription CVR")).toBe("10.00%");
  });

  it("displays the Profile funnel summary and marks spending conversion partial when counts are incomplete", async () => {
    ofResult.links = [
      LINK({ id: 1, name: "Link one", clicks: 200, subscribers: 40 }),
      LINK({ id: 2, name: "Link two", clicks: 200, subscribers: 40 }),
    ];
    earnings = {
      available: true,
      pending: 0,
      links: [
        { id: 1, earnings_cents: 5000, earnings_net_cents: 4000, fans_who_spent: 10, fans_counted: 40, net_missing_count: 0 },
        { id: 2, earnings_cents: 5000, earnings_net_cents: 4000, fans_who_spent: 10, fans_counted: 40, net_missing_count: 0 },
      ],
    };
    const panel = await dashboard();
    const funnel = within(panel).getByRole("list", { name: "Profile funnel steps" });
    await waitFor(() => expect(funnel.querySelector('[data-funnel-value="clicks"]')?.textContent).toBe("400"));
    expect(funnel.querySelector('[data-funnel-value="subscribers"]')?.textContent).toBe("80");
    expect(funnel.querySelector('[data-funnel-rate="subscribers"]')?.textContent).toBe("20.00% of clicks");
    expect(funnel.querySelector('[data-funnel-value="spending"]')?.textContent).toBe("20");
    expect(funnel.querySelector('[data-funnel-rate="spending"]')?.textContent).toBe("25.00% of counted fans");

    cleanup();
    earnings = {
      available: true,
      pending: 0,
      links: [
        { id: 1, earnings_cents: 5000, earnings_net_cents: 4000, fans_who_spent: 10, fans_counted: 40, net_missing_count: 0 },
        { id: 2, earnings_cents: null, earnings_net_cents: null, fans_who_spent: null, fans_counted: null, net_missing_count: 0 },
      ],
    };
    const partialPanel = await dashboard();
    const partialFunnel = within(partialPanel).getByRole("list", { name: "Profile funnel steps" });
    await waitFor(() => expect(partialFunnel.querySelector('[data-funnel-value="spending"]')?.textContent).toBe("10 *"));
    expect(partialFunnel.querySelector('[data-funnel-rate="spending"]')?.textContent).toBe("25.00% * of counted fans");
  });
});

describe("the creator filter", () => {
  it("moves out of the page header into the filter bar", async () => {
    await mount();
    expect(screen.queryByText("Account")).toBeNull();
    expect(screen.getAllByRole("combobox", { name: "Creator" })).toHaveLength(1);
  });

  it("makes the next tracking-link read carry the second Creator's account_id", async () => {
    await mount();
    expect(relayGet).toHaveBeenCalledWith(`/admin/of-tracking-links?account_id=${A.id}`);
    relayGet.mockClear();
    choose(screen.getByRole("combobox", { name: "Creator" }), /Creator B$/);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith(`/admin/of-tracking-links?account_id=${B.id}`));
    expect(relayGet).not.toHaveBeenCalledWith(`/admin/of-tracking-links?account_id=${A.id}`);
  });
});


describe("the page header (ticket 59)", () => {
  it("carries the report time zone after the title, with its info icon and \"Set by your organization\"", async () => {
    await mount();
    const zone = await screen.findByText("UTC+05:30");
    const title = screen.getByRole("heading", { level: 1, name: "Tracking links" });
    expectBefore(title, zone);
    const tip = screen.getByRole("img", { name: "Set by your organization" });
    expectBefore(zone, tip);
    expect(tip.querySelector("svg")).toBeTruthy();
    expectInCapture("growth-tracking-links#9", "Set by your organization");
    expectInCapture("growth-tracking-links#8", "InfoCircleLine,{size:16}");
  });

  it("prints Date created in the report time zone the header names", async () => {
    ofResult.links = [LINK({ id: 1, name: "Late link", created_at: "2026-03-14T20:00:00Z" })];
    renderWithProviders(<TrackingLinksPage />);
    await screen.findByText("UTC+05:30");
    await waitFor(() => expect(cell("Late link", "Date created").textContent).toBe("3/15/2026"));
  });

  it("sets the title 24px weight 500 in a 16px-padded header, on this page only (#4, #5)", async () => {
    await mount();
    const title = screen.getByRole("heading", { level: 1, name: "Tracking links" });
    expect(title.classList.contains("font-medium")).toBe(true);
    expect(title.classList.contains("font-semibold")).toBe(false);
    expect(title.closest("header")?.classList.contains("p-4")).toBe(true);
    cleanup();
    renderWithProviders(<SmartListsPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Smart lists" }).classList.contains("font-semibold")).toBe(true);
  });
});

describe("the tabs, filters and tooltips (ticket 59)", () => {
  it("draws the tabs as the bundle's toggle buttons: the selected one filled, none underlined", async () => {
    await mount();
    const on = screen.getByRole("tab", { name: "Links list" });
    const off = screen.getByRole("tab", { name: "Dashboard" });
    expect(on.classList.contains("bg-[#2c2c2c]")).toBe(true);
    expect(off.classList.contains("bg-[#2c2c2c]")).toBe(false);
    for (const t of [on, off]) {
      expect(t.classList.contains("h-9")).toBe(true);
      expect(t.classList.contains("border-b-2")).toBe(false);
    }
    expect(screen.getByRole("tablist").classList.contains("border-b")).toBe(false);
  });

  it("leads the search, Source, Tag and Date created controls with their icons", async () => {
    await mount();
    const controls = [
      screen.getByPlaceholderText("Search tracking link name"),
      within(screen.getByRole("group", { name: "Date created" })).getByText("Date created"),
    ];
    for (const name of ["Source", "Tag"]) {
      const cb = screen.getByRole("combobox", { name });
      const svgs = cb.querySelectorAll("svg");
      expect(svgs.length, name).toBe(2);
      expect(svgs[0].getAttribute("aria-hidden")).toBe("true");
      expectBefore(svgs[0], within(cb).getByText(name));
    }
    for (const c of controls) {
      const icon = c.parentElement?.querySelector("svg");
      expect(icon, c.outerHTML).toBeTruthy();
      expect(icon?.getAttribute("aria-hidden")).toBe("true");
      expectBefore(icon!, c);
    }
  });

  it("puts the bundle's tooltip on the Subscription CVR head, and on no count", async () => {
    await mount();
    const ths = within(table()).getAllByRole("columnheader");
    const th = (t: string) => ths[headers().indexOf(t)];
    expect(within(th("Subscription CVR")).getByLabelText(
      "Subscription conversion rate: Percentage of clicks that become subscribers. Includes those who signed up for free trial subscription through the tracking link",
    ).querySelector("svg")).toBeTruthy();
    for (const t of ["Tracking link", "Date created", "Clicks", "Subs"]) expect(th(t).querySelector("svg"), t).toBeNull();
  });

  it("puts the bundle's tooltip on the Avg CPC, Avg CPS, Subscription CVR and Avg ROI cards only", async () => {
    await mount();
    fireEvent.click(screen.getByRole("tab", { name: "Dashboard" }));
    const panel = screen.getByRole("tabpanel", { name: "Dashboard" });
    const card = (t: string) => within(panel).getByText(t).closest('[role="group"]') as HTMLElement;
    const tips: Record<string, string> = {
      "Avg CPC": "Cost per click: Promo cost divided by number of clicks",
      "Avg CPS": "Cost per subscriber: Promo cost divided by number of subscribers, including those on free trial; average acquisition cost of a subscriber",
      "Subscription CVR": "Subscription conversion rate: Percentage of clicks that become subscribers. Includes those who signed up for free trial subscription through the tracking link",
      "Avg ROI": "Return of investment: Profit divided by Promo cost, multiplied by 100.",
    };
    for (const [t, tip] of Object.entries(tips)) expect(within(card(t)).getByRole("img", { name: tip }), t).toBeTruthy();
    for (const t of ["Total clicks", "Total subs", "Total earnings"]) expect(card(t).querySelector("svg"), t).toBeNull();
  });
});

describe("the update row, copy feedback, pager and house lines (ticket 59)", () => {
  it("says when the links were last read from OnlyFans, labelled as ours, above the table, never the bundle's 2 hours", async () => {
    await mount();
    const row = screen.getByText(/^Last read from OnlyFans at /);
    expect(within(row.parentElement as HTMLElement).getByTitle(EXTRA_LABEL)).toBeTruthy();
    expectBefore(row, table());
    expect(screen.queryByText(/once every 2 hours/)).toBeNull();
  });

  it("says \"Link copied\" for 5 s after a copy, then \"Copy link\" again (#61)", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await mount();
    expectInCapture("growth-tracking-links#61", "Link copied");
    vi.useFakeTimers();
    try {
      const btn = within(cell("Link one", "Tracking link")).getByRole("button", { name: "Copy link" });
      await act(async () => { fireEvent.click(btn); });
      expect(writeText).toHaveBeenCalledWith("https://example.test/c11");
      expect(btn.textContent).toBe("Link copied");
      act(() => { vi.advanceTimersByTime(4999); });
      expect(btn.textContent).toBe("Link copied");
      act(() => { vi.advanceTimersByTime(1); });
      expect(btn.textContent).toBe("Copy link");
    } finally {
      vi.useRealTimers();
    }
  });

  it("pages the rows 50 at a time by default, by 10 / 20 / 50 (#66)", async () => {
    ofResult.links = Array.from({ length: 12 }, (_, i) => LINK({ id: i + 1, code: 100 + i, name: `Row ${i + 1}` }));
    renderWithProviders(<TrackingLinksPage />);
    await waitFor(() => expect(screen.getByText("Row 12")).toBeTruthy());
    expectInCapture("growth-tracking-links#66", 'PAGE_SIZE_OPTIONS=["10","20","50"];const DEFAULT_PAGE_SIZE=50');
    const pager = screen.getByRole("navigation", { name: "Pagination" });
    const size = screen.getByRole("combobox", { name: "Per page" });
    expect(size.textContent).toBe("50");
    expect(optionsOf(size)).toEqual(["10", "20", "50"]);
    choose(size, "10");
    expect(within(table()).getByText("Row 10")).toBeTruthy();
    expect(within(table()).queryByText("Row 11")).toBeNull();
    fireEvent.click(within(pager).getByRole("button", { name: "Page 2" }));
    expect(within(table()).queryByText("Row 1")).toBeNull();
    expect(within(table()).getByText("Row 11")).toBeTruthy();
    expect(within(table()).getByText("Row 12")).toBeTruthy();
    expect((within(pager).getByRole("button", { name: "Next page" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(pager).getByRole("button", { name: "Previous page" }));
    expect(within(table()).getByText("Row 1")).toBeTruthy();
  });

  it("shows no pager when there are no rows, as the bundle's", async () => {
    ofResult = { ...ofResult, links: [] };
    renderWithProviders(<TrackingLinksPage />);
    await waitFor(() => expect(within(table()).getByText("No data")).toBeTruthy());
    expect(screen.queryByRole("navigation", { name: "Pagination" })).toBeNull();
  });

  it("labels the house lines that stand in for the bundle's reconnect state as ours (#68)", async () => {
    ofResult = { links: [], username: null, url_verified: false, of_available: false };
    renderWithProviders(<TrackingLinksPage />);
    const line = await screen.findByText(/OnlyFans not reachable/);
    expect(within(line).getByTitle(EXTRA_LABEL)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Dashboard" }));
    const dash = await within(screen.getByRole("tabpanel", { name: "Dashboard" })).findByText(/OnlyFans not reachable/);
    expect(within(dash).getByTitle(EXTRA_LABEL)).toBeTruthy();
  });

  it("draws placeholder rows, not a Loading line or No data, while the links read runs", async () => {
    relayGet.mockImplementation((path: string) =>
      String(path) === "/admin/accounts"
        ? Promise.resolve({ accounts: [A, B], active_account_id: null })
        : new Promise(() => {}),
    );
    renderWithProviders(<TrackingLinksPage />);
    await waitFor(() => expect(table().querySelectorAll("tbody [data-loading]").length).toBeGreaterThan(0));
    expect(screen.queryByText(/^Loading/)).toBeNull();
    expect(within(table()).queryByText("No data")).toBeNull();
  });
});

describe("earnings: claimers x the ledger", () => {
  beforeEach(() => {
    earnings = {
      available: true,
      links: [
        { id: 1, earnings_cents: 123450, earnings_net_cents: 98760, fans_who_spent: 5, fans_counted: 25, net_missing_count: 0 },
        { id: 2, earnings_cents: 0, earnings_net_cents: 0, fans_who_spent: 0, fans_counted: 0, net_missing_count: 0 },
      ],
    };
  });

  async function mountWithEarnings() {
    await mount();
    await waitFor(() => expect(headers()).toContain("Earnings"));
  }

  it("draws Earnings, Fans who spent, Spending CVR, EPC and AEPS in the capture's order, net by default", async () => {
    await mountWithEarnings();
    expect(headers().slice(1)).toEqual([
      "Tracking link", "Date created", "Clicks", "Subs", "Subscription CVR", "Earnings", "Fans who spent", "Spending CVR", "EPC", "AEPS",
      "Actions",
    ]);
    expect(relayGet).toHaveBeenCalledWith(`/admin/of-tracking-links/earnings?account_id=${A.id}`);
    expect(screen.getByRole("switch", { name: "Show net earnings" }).getAttribute("aria-checked")).toBe("true");
    expect(cell("Link one", "Earnings").textContent).toBe("$988");
    expect(cell("Link one", "Fans who spent").textContent).toBe("5");
    expect(cell("Link one", "Spending CVR").textContent).toBe("20.00%");
    expect(cell("Link one", "EPC").textContent).toBe("$4.94");
    expect(cell("Link one", "AEPS").textContent).toBe("$39.50");
    expect(cell("Link two", "Earnings").textContent).toBe("$0");
    expect(cell("Link two", "EPC").textContent).toBe("—");
    expect(cell("Link two", "AEPS").textContent).toBe("—");
  });

  it("draws the bundle's column widths, so no head prints over its neighbour, and scrolls sideways past the panel", async () => {
    await mountWithEarnings();
    const table = screen.getByRole("table", { name: "Links list" });
    const ths = within(table).getAllByRole("columnheader");
    const width = (t: string) => parseInt(ths[headers().indexOf(t)].style.width, 10);
    expect(ths).toHaveLength(12);
    expect([width("Subscription CVR"), width("Earnings"), width("Fans who spent"), width("Spending CVR"), width("EPC"), width("AEPS")])
      .toEqual([179, 139, 185, 159, 123, 123]);
    expect(ths.every((th) => th.classList.contains("whitespace-normal"))).toBe(true);
    expect(table.parentElement?.classList.contains("overflow-auto")).toBe(true);
    expect(table.parentElement?.classList.contains("max-h-[calc(100dvh-300px)]")).toBe(true);
  });

  it("casts a shadow left of the fixed Actions column when more content exists to the right, and right of Tracking link when scrolled right", async () => {
    await mountWithEarnings();
    const table = screen.getByRole("table", { name: "Links list" });
    const wrapper = table.parentElement as HTMLElement;
    const actions = [within(table).getByRole("columnheader", { name: "Actions" }), cell("Link one", "Actions")];
    const names = [within(table).getByRole("columnheader", { name: "Tracking link" }), cell("Link one", "Tracking link")];
    Object.defineProperty(wrapper, "clientWidth", { configurable: true, value: 600 });
    Object.defineProperty(wrapper, "scrollWidth", { configurable: true, value: 1200 });
    Object.defineProperty(wrapper, "scrollLeft", { configurable: true, value: 0 });
    fireEvent.scroll(wrapper);
    for (const el of actions) expect(el.className).toMatch(/(^| )after:shadow-\[/);
    for (const el of names) expect(el.className).not.toMatch(/(^| )after:shadow-\[/);
    Object.defineProperty(wrapper, "scrollLeft", { configurable: true, value: 600 });
    fireEvent.scroll(wrapper);
    for (const el of actions) expect(el.className).not.toMatch(/(^| )after:shadow-\[/);
    for (const el of names) expect(el.className).toMatch(/(^| )after:shadow-\[/);
  });

  it("switches every money cell to gross with Show net earnings off, and the Dashboard follows the same switch", async () => {
    await mountWithEarnings();
    fireEvent.click(screen.getByRole("switch", { name: "Show net earnings" }));
    expect(cell("Link one", "Earnings").textContent).toBe("$1,235");
    expect(cell("Link one", "EPC").textContent).toBe("$6.17");
    expect(cell("Link one", "AEPS").textContent).toBe("$49.38");
    fireEvent.click(screen.getByRole("tab", { name: "Dashboard" }));
    const panel = screen.getByRole("tabpanel", { name: "Dashboard" });
    const sw = within(panel).getByRole("switch", { name: "Show net earnings" });
    expect(sw.getAttribute("aria-checked")).toBe("false");
    const total = () => (within(panel).getByText("Total earnings").closest('[role="group"]') as HTMLElement).lastElementChild?.textContent;
    expect(total()).toBe("$1,235");
    fireEvent.click(sw);
    expect(total()).toBe("$988");
  });

  it("shows — for a link OnlyFans failed on, and the rest of the row still fills", async () => {
    earnings.links = [
      { id: 1, earnings_cents: 5000, earnings_net_cents: 4000, fans_who_spent: 1, fans_counted: 1, net_missing_count: 0 },
      { id: 2, earnings_cents: null, earnings_net_cents: null, fans_who_spent: null, fans_counted: null, net_missing_count: 0 },
    ];
    await mountWithEarnings();
    expect(cell("Link two", "Earnings").textContent).toBe("—");
    expect(cell("Link two", "Fans who spent").textContent).toBe("—");
    expect(cell("Link two", "Clicks").textContent).toBe("0");
  });

  it("keeps the earnings columns and the net switch hidden while the earnings read is unavailable", async () => {
    earnings = { available: false, links: [] };
    await mount();
    expect(headers()).not.toContain("Earnings");
    expect(screen.queryByRole("switch", { name: "Show net earnings" })).toBeNull();
  });

  it("marks a net Earnings figure partial when OnlyFans has no net for some of its transactions", async () => {
    (earnings.links[0] as Record<string, unknown>).net_missing_count = 2;
    await mountWithEarnings();
    const c = cell("Link one", "Earnings");
    expect(c.textContent).toBe("$988 *");
    expect(c.getAttribute("title")).toMatch(/^Partial/);
    fireEvent.click(screen.getByRole("switch", { name: "Show net earnings" }));
    expect(cell("Link one", "Earnings").textContent).toBe("$1,235");
    expect(cell("Link one", "Earnings").getAttribute("title")).toBeNull();
  });

  it("uses the link's claimers for Spending CVR and AEPS, the fans its numerators are counted from", async () => {
    (earnings.links[0] as Record<string, unknown>).fans_counted = 20;
    await mountWithEarnings();
    fireEvent.click(screen.getByRole("switch", { name: "Show net earnings" }));
    expect(cell("Link one", "Spending CVR").textContent).toBe("25.00%");
    expect(cell("Link one", "AEPS").textContent).toBe("$61.73");
  });

  it("sums clicks, subs and earnings over the same links, deactivated ones only with Show deactivated links on, partial when a link has no figure", async () => {
    ofResult.links = [
      ...LINKS,
      LINK({ id: 3, code: 13, name: "Link gone", clicks: 50, subscribers: 4, is_deleted: true }),
      LINK({ id: 4, code: 14, name: "Link failed", clicks: 1, subscribers: 1 }),
    ];
    earnings.links = [
      ...earnings.links,
      { id: 3, earnings_cents: 10000, earnings_net_cents: 8000, fans_who_spent: 1, fans_counted: 4, net_missing_count: 0 },
      { id: 4, earnings_cents: null, earnings_net_cents: null, fans_who_spent: null, fans_counted: null, net_missing_count: 0 },
    ];
    renderWithProviders(<TrackingLinksPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Dashboard" }));
    const panel = screen.getByRole("tabpanel", { name: "Dashboard" });
    const value = () => (within(panel).getByText("Total earnings").closest('[role="group"]') as HTMLElement).lastElementChild as HTMLElement;
    const clicks = () => (within(panel).getByText("Total clicks").closest('[role="group"]') as HTMLElement).lastElementChild?.textContent;
    await waitFor(() => expect(value().textContent).toBe("$988 *"));
    expect(value().getAttribute("title")).toMatch(/^Partial/);
    expect(clicks()).toBe("201");
    fireEvent.click(within(panel).getByRole("switch", { name: "Show deactivated links" }));
    expect(value().textContent).toBe("$1,068 *");
    expect(clicks()).toBe("251");
    fireEvent.click(screen.getByRole("tab", { name: "Links list" }));
    expect(screen.getByRole("switch", { name: "Show deactivated links" }).getAttribute("aria-checked")).toBe("true");
    expect(within(table()).getByText("Link gone")).toBeTruthy();
  });

  it("opens Details: the link's fans with Total, Lifetime, Subs, Posts, Messages, Streams, Tips, a Total: row and a fan search", async () => {
    const fan = fanRow;
    fansResult = {
      fans: [
        fan(11, "Alice", { subs: 1000, messages: 2500, tips: 500 }),
        fan(12, "Bob", { posts: 300, streams: 200 }),
        fan(13, "Cara", {}, { also_claimed_by: [2] }),
      ],
      counted_from: "2026-07-20T00:00:00Z",
    };
    await mountWithEarnings();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    const details = await screen.findByRole("region", { name: "Details" });
    expect(within(details).getByText("Link one")).toBeTruthy();
    expect(relayGet).toHaveBeenCalledWith(`/admin/of-tracking-links/1/fans?account_id=${A.id}`);
    const t = within(details).getByRole("table", { name: "Link fans" });
    await waitFor(() => expect(within(t).getByText("Alice")).toBeTruthy());
    expect(within(t).getAllByRole("columnheader").map((th) => th.textContent)).toEqual([
      "Fan", "Total", "Lifetime", "Subs", "Posts", "Messages", "Streams", "Tips",
    ]);
    const row = (label: string) =>
      within(within(t).getByText(label).closest("tr") as HTMLElement).getAllByRole("cell").map((c) => c.textContent);
    expect(row("Alice").slice(1)).toEqual(["$32", "—", "$8", "$0", "$20", "$0", "$4"]);
    expect(row("Total:").slice(1)).toEqual(["$36", "", "$8", "$2", "$20", "$2", "$4"]);
    expect(within(t).getByText(/also came through another link/)).toBeTruthy();
    expect(within(details).getByText(/Spend from our ledger since .*2026/)).toBeTruthy();
    fireEvent.change(within(details).getByPlaceholderText("Search fan name"), { target: { value: "bob" } });
    expect(within(t).queryByText("Alice")).toBeNull();
    expect(within(t).queryByText("Total:")).toBeNull();
    expect(row("Total (filtered):")[1]).toBe("$4");
    fireEvent.click(within(details).getByRole("button", { name: /Tracking links/ }));
    expect(screen.getByRole("table", { name: "Links list" })).toBeTruthy();
  });

  it("Details of a EUR Creator read in EUR", async () => {
    const row: Record<string, unknown> = { fan_id: 11, name: "Alice", username: "u11", net_missing_count: 0, also_claimed_by: [] };
    for (const k of ["subs", "posts", "messages", "streams", "tips", "other"]) { row[`${k}_cents`] = 0; row[`${k}_net_cents`] = 0; }
    fansResult = { fans: [{ ...row, tips_cents: 2203, tips_net_cents: 2203, total_cents: 2203, total_net_cents: 2203 }], counted_from: null, currency: "EUR" };
    await mountWithEarnings();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    const t = within(await screen.findByRole("region", { name: "Details" })).getByRole("table", { name: "Link fans" });
    await waitFor(() => expect(within(t).getByText("Alice")).toBeTruthy());
    const cells = within(within(t).getByText("Alice").closest("tr") as HTMLElement).getAllByRole("cell").map((c) => c.textContent);
    expect([cells[1], cells[7]]).toEqual(["€22.03", "€22.03"]);
  });

  it("Details says it is still counting while the relay walks links' fans", async () => {
    fansResult = { fans: [], counted_from: null, pending: 3, counting: true };
    await mountWithEarnings();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    const details = await screen.findByRole("region", { name: "Details" });
    expect(await within(details).findByText("Counting fans from OnlyFans… 3 links left")).toBeTruthy();
    expect(within(details).queryByText("No data")).toBeNull();
  });

  it("Details says No data for a link already counted while other links still count", async () => {
    fansResult = { fans: [], counted_from: null, pending: 3, counting: false };
    await mountWithEarnings();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    const details = await screen.findByRole("region", { name: "Details" });
    expect(await within(details).findByText("No data")).toBeTruthy();
    expect(within(details).queryByText(/Counting fans from OnlyFans/)).toBeNull();
  });

  it("Details stops polling once the fans read fails", async () => {
    fansResult = { fans: [], counted_from: null, pending: 2, counting: true };
    await mountWithEarnings();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
      const details = await screen.findByRole("region", { name: "Details" });
      await within(details).findByText("Counting fans from OnlyFans… 2 links left");
      const fansReads = () => relayGet.mock.calls.filter(([p]) => /\/fans\?/.test(String(p))).length;
      const real = relayGet.getMockImplementation()!;
      relayGet.mockImplementation((path: string) =>
        /\/fans\?/.test(String(path)) ? Promise.reject(new Error("502")) : real(path));
      await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
      await waitFor(() => expect(within(details).getByText("Unable to load page. Try again later")).toBeTruthy());
      const failed = fansReads();
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      expect(fansReads()).toBe(failed);
    } finally {
      vi.useRealTimers();
    }
  });

  it("Details polls while counting and swaps the Counting row for the fans once they land", async () => {
    const row: Record<string, unknown> = { fan_id: 11, name: "Alice", username: "u11", net_missing_count: 0, also_claimed_by: [] };
    for (const k of ["total", "subs", "posts", "messages", "streams", "tips", "other"]) { row[`${k}_cents`] = 0; row[`${k}_net_cents`] = 0; }
    fansResult = { fans: [], counted_from: null, pending: 2, counting: true };
    await mountWithEarnings();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
      const details = await screen.findByRole("region", { name: "Details" });
      await within(details).findByText("Counting fans from OnlyFans… 2 links left");
      const fansReads = () => relayGet.mock.calls.filter(([p]) => /\/fans\?/.test(String(p))).length;
      const before = fansReads();
      fansResult = { fans: [row], counted_from: null, pending: 0, counting: false };
      await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
      await waitFor(() => expect(within(details).getByText("Alice")).toBeTruthy());
      expect(fansReads()).toBe(before + 1);
      expect(within(details).queryByText(/Counting fans from OnlyFans/)).toBeNull();
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      expect(fansReads()).toBe(before + 1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("Details warns the split may shift while other links are still counted", async () => {
    const row: Record<string, unknown> = { fan_id: 11, name: "Alice", username: "u11", net_missing_count: 0, also_claimed_by: [] };
    for (const k of ["total", "subs", "posts", "messages", "streams", "tips", "other"]) { row[`${k}_cents`] = 0; row[`${k}_net_cents`] = 0; }
    fansResult = { fans: [row], counted_from: null, pending: 1 };
    await mountWithEarnings();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    const details = await screen.findByRole("region", { name: "Details" });
    expect(await within(details).findByText("Still counting 1 link; figures may shift.")).toBeTruthy();
    expect(within(details).getByText("Alice")).toBeTruthy();
  });

  it("Details Total: sums every fan of the link, not just the page shown", async () => {
    fansResult = { fans: Array.from({ length: 55 }, (_, i) => fanRow(100 + i, `Fan ${i}`, { tips: 100 })), counted_from: null };
    await mountWithEarnings();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    const t = within(await screen.findByRole("region", { name: "Details" })).getByRole("table", { name: "Link fans" });
    await waitFor(() => expect(within(t).getByText("Fan 0")).toBeTruthy());
    expect(within(t).queryByText("Fan 54")).toBeNull();
    const total = within(within(t).getByText("Total:").closest("tr") as HTMLElement).getAllByRole("cell").map((c) => c.textContent);
    expect(total[1]).toBe("$44");
  });

  it("Details Lifetime: reads the page's fans from the lifetime endpoint, — while it loads (never the OF-only stored figure) and when none", async () => {
    fansResult = {
      fans: [
        fanRow(11, "Alice", { tips: 500 }, { lifetime_net_cents: 1000 }),
        fanRow(12, "Bob", {}, { lifetime_net_cents: 2000 }),
        fanRow(13, "Cara", {}, { lifetime_net_cents: null }),
      ],
      counted_from: null,
    };
    let answer: (v: unknown) => void = () => {};
    lifetimeResult = new Promise((res) => { answer = res; });
    await mountWithEarnings();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    const details = await screen.findByRole("region", { name: "Details" });
    const t = within(details).getByRole("table", { name: "Link fans" });
    await waitFor(() => expect(within(t).getByText("Alice")).toBeTruthy());
    const life = (name: string) => within(within(t).getByText(name).closest("tr") as HTMLElement).getAllByRole("cell")[2].textContent;
    expect([life("Alice"), life("Bob"), life("Cara")]).toEqual(["—", "—", "—"]);
    expect(relayGet).toHaveBeenCalledWith(`/admin/of-tracking-links/1/lifetime?account_id=${A.id}&fan_ids=11,12,13`);
    await act(async () => { answer({ fans: { "11": { lifetime_net_cents: 12345 }, "12": { lifetime_net_cents: null } }, as_of: "2026-12-09T00:00:00Z" }); });
    await waitFor(() => expect(life("Alice")).toBe("$123"));
    expect([life("Bob"), life("Cara")]).toEqual(["—", "—"]);
    expect(within(t).getByRole("columnheader", { name: /Lifetime/ }).querySelector("[aria-label], [title]")).toBeTruthy();
    expect(LIFETIME_TIP).toMatch(/net/);
  });

  it("marks coverage: Earnings since on the list and Dashboard, (incomplete) on Details' ledger line", async () => {
    earnings.coverage = { since: "2026-09-10T00:00:00Z", incomplete: true };
    fansResult = { fans: [fanRow(11, "Alice", {})], counted_from: "2026-07-20T00:00:00Z", coverage: { since: "2026-09-10T00:00:00Z", incomplete: true } };
    await mountWithEarnings();
    expect(await screen.findByText(/^Earnings since .*2026 \(incomplete\)$/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Dashboard" }));
    const panel = screen.getByRole("tabpanel", { name: "Dashboard" });
    expect(within(panel).getByText(/^Earnings since .*2026 \(incomplete\)$/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Links list" }));
    await waitFor(() => expect(headers()).toContain("Earnings"));
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    const details = await screen.findByRole("region", { name: "Details" });
    const line = await within(details).findByText(/Spend from our ledger since/);
    expect(line.textContent).toMatch(/since \S*2026\S* \(incomplete\)/);
    expect(line.textContent).not.toMatch(/7\/20|20\/7/);
  });

  it("shows — with a reason for a link that ended before the ledger starts, and the Dashboard total reads partial", async () => {
    earnings.links = [
      earnings.links[0],
      { id: 2, earnings_cents: null, earnings_net_cents: null, fans_who_spent: null, fans_counted: null, net_missing_count: 0, pre_ledger: true },
    ];
    await mountWithEarnings();
    const c = cell("Link two", "Earnings");
    expect(c.textContent).toBe("—");
    expect(c.getAttribute("title")).toBe(PRE_LEDGER_HINT);
    fireEvent.click(screen.getByRole("tab", { name: "Dashboard" }));
    const panel = screen.getByRole("tabpanel", { name: "Dashboard" });
    expect((within(panel).getByText("Total earnings").closest('[role="group"]') as HTMLElement).lastElementChild?.textContent).toBe("$988 *");
  });

  it("Details of a pre-ledger link shows — per fan and in the Total: row, never $0", async () => {
    const blank = Object.fromEntries(["total", "subs", "posts", "messages", "streams", "tips", "other"]
      .flatMap((k) => [[`${k}_cents`, null], [`${k}_net_cents`, null]]));
    fansResult = {
      fans: [fanRow(11, "Alice", {}, { ...blank, net_missing_count: null }), fanRow(12, "Bob", {}, { ...blank, net_missing_count: null })],
      counted_from: null, pre_ledger: true,
    };
    await mountWithEarnings();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    const t = within(await screen.findByRole("region", { name: "Details" })).getByRole("table", { name: "Link fans" });
    await waitFor(() => expect(within(t).getByText("Alice")).toBeTruthy());
    const cells = (label: string) => within(within(t).getByText(label).closest("tr") as HTMLElement).getAllByRole("cell")
      .map((c) => c.textContent).filter((_, i) => i !== 0 && i !== 2);
    for (const label of ["Alice", "Bob", "Total:"]) expect(cells(label).every((x) => x === "—"), label).toBe(true);
    fireEvent.change(within(screen.getByRole("region", { name: "Details" })).getByRole("textbox", { name: "Search fan name" }), { target: { value: "ali" } });
    expect(cells("Total (filtered):").every((x) => x === "—")).toBe(true);
  });

  it("says the bundle's \"Unable to load page\" when the Details read fails", async () => {
    relayGet.mockImplementation((path: string) => {
      const p = String(path);
      if (/\/fans/.test(p)) return Promise.reject(new Error("502"));
      if (p.startsWith("/admin/of-tracking-links/earnings")) return Promise.resolve(earnings);
      if (p.startsWith("/admin/of-tracking-links")) return Promise.resolve(ofResult);
      if (p === "/admin/accounts") return Promise.resolve({ accounts: [A, B], active_account_id: null });
      return Promise.resolve({});
    });
    await mountWithEarnings();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Details" }));
    expect(await screen.findByText("Unable to load page. Try again later")).toBeTruthy();
  });
});

describe("Edit: Promo cost, Source and Tag, and the columns they fill", () => {
  beforeEach(() => {
    ofResult = {
      ...ofResult,
      links: [
        { ...LINKS[0], promo_cost_cents: 25000, link_source: "Reddit", tags: ["spring", "ads"] },
        { ...LINKS[1], promo_cost_cents: null, link_source: null, tags: [] },
      ],
      sources: ["Reddit", "Twitter"],
      tags: ["ads", "spring"],
    } as typeof ofResult;
    earnings = {
      available: true,
      links: [
        { id: 1, earnings_cents: 123450, earnings_net_cents: 98760, fans_who_spent: 5, fans_counted: 25, net_missing_count: 0 },
        { id: 2, earnings_cents: 0, earnings_net_cents: 0, fans_who_spent: 0, fans_counted: 0, net_missing_count: 0 },
      ],
    };
  });

  it("fills Promo cost, Profit, CPC, CPS, ROI, Source and Tag, with — where there is no cost", async () => {
    await mount();
    await waitFor(() => expect(headers()).toContain("ROI"));
    expect(headers()).toEqual(expect.arrayContaining(["Promo cost", "Profit", "CPC", "CPS", "ROI", "Source", "Tag"]));
    expect(headers()).not.toContain("List");
    const one = (t: string) => cell("Link one", t).textContent;
    expect([one("Promo cost"), one("Profit"), one("CPC"), one("CPS"), one("ROI"), one("Source"), one("Tag")])
      .toEqual(["$250", "$738", "$1.25", "$10", "295.04%", "Reddit", "spring, ads"]);
    for (const t of ["Promo cost", "Profit", "CPC", "CPS", "ROI", "Source", "Tag"]) {
      expect(cell("Link two", t).textContent, t).toBe("—");
    }
    fireEvent.click(screen.getByRole("switch", { name: "Show net earnings" }));
    expect(one("Profit")).toBe("$985");
    expect(one("ROI")).toBe("393.80%");
  });

  it("prints a loss with its sign: a $1,000 cost over $988 net is Profit -$12, ROI -1.24%", async () => {
    ofResult.links[0] = { ...(ofResult.links[0] as object), promo_cost_cents: 100000 };
    await mount();
    await waitFor(() => expect(headers()).toContain("ROI"));
    expect(cell("Link one", "Profit").textContent).toBe("-$12");
    expect(cell("Link one", "ROI").textContent).toBe("-1.24%");
  });

  it("filters the rows by Source and Tag over the values in use", async () => {
    await mount();
    const source = screen.getByRole("combobox", { name: "Source" });
    expect(optionsOf(source)).toEqual(["All sources", "Reddit", "Twitter"]);
    choose(source, "Reddit");
    expect(screen.queryByText("Link two")).toBeNull();
    expect(screen.getByText("Link one")).toBeTruthy();
    choose(source, "Twitter");
    expect(screen.queryByText("Link one")).toBeNull();
    choose(source, "All sources");
    choose(screen.getByRole("combobox", { name: "Tag" }), "ads");
    expect(screen.queryByText("Link two")).toBeNull();
  });

  it("opens the editor on the link and saves Source, Promo cost and Tag to the relay, never OnlyFans", async () => {
    await mount();
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Edit Link one" }));
    const dlg = screen.getByRole("dialog", { name: "Edit tracking link" });
    const name = within(dlg).getByRole("textbox", { name: "Tracking link name" }) as HTMLInputElement;
    expect([name.value, name.disabled]).toEqual(["Link one", true]);
    expect((within(dlg).getByRole("combobox", { name: "Source Optional" }) as HTMLInputElement).value).toBe("Reddit");
    const cost = within(dlg).getByRole("textbox", { name: "Promo cost Optional" }) as HTMLInputElement;
    expect(cost.value).toBe("250.00");
    fireEvent.change(cost, { target: { value: "1250.5" } });
    fireEvent.blur(cost);
    expect(cost.value).toBe("1,250.50");
    fireEvent.click(within(dlg).getByRole("button", { name: "Remove tag ads" }));
    const tag = within(dlg).getByRole("combobox", { name: "Tag Optional" });
    fireEvent.change(tag, { target: { value: "bio" } });
    fireEvent.keyDown(tag, { key: "Enter" });
    const list = within(dlg).getByRole("combobox", { name: "List Optional" }) as HTMLButtonElement;
    expect(list.disabled).toBe(false);
    await waitFor(() => expect(list.textContent).not.toMatch(/Loading/));
    expect(optionsOf(list)).toEqual(["None", "VIP", "Whales"]);
    choose(list, "VIP");
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(relayPut).toHaveBeenCalledWith("/admin/link-meta", {
      account_id: A.id, kind: "campaign", of_id: 1, promo_cost: 1250.5, source: "Reddit", tags: ["spring", "bio"],
      list_id: "900001", list_name: "VIP",
    }, { cellAccountId: "1000001" });
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("refuses a promo cost that is not an amount, and saves nothing", async () => {
    await mount();
    fireEvent.click(within(actions("Link two")).getByRole("button", { name: "Edit Link two" }));
    const dlg = screen.getByRole("dialog", { name: "Edit tracking link" });
    fireEvent.change(within(dlg).getByRole("textbox", { name: "Promo cost Optional" }), { target: { value: "12.345" } });
    expect(within(dlg).getByText(/Enter an amount/)).toBeTruthy();
    expect((within(dlg).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    expect(relayPut).not.toHaveBeenCalled();
  });

  it("fills the List column with the list's name, and keeps a stored List OnlyFans no longer lists", async () => {
    ofResult.links[0] = { ...(ofResult.links[0] as object), list_id: "900009", list_name: "Old promo fans" };
    await mount();
    await waitFor(() => expect(headers()).toContain("List"));
    expect(cell("Link one", "List").textContent).toBe("Old promo fans");
    expect(cell("Link two", "List").textContent).toBe("—");
    fireEvent.click(within(actions("Link one")).getByRole("button", { name: "Edit Link one" }));
    const dlg = screen.getByRole("dialog", { name: "Edit tracking link" });
    const list = within(dlg).getByRole("combobox", { name: "List Optional" });
    fireEvent.click(list);
    await within(screen.getByRole("listbox")).findByRole("option", { name: "Whales" });
    fireEvent.click(list);
    expect(optionsOf(list)).toEqual(["None", "Old promo fans", "VIP", "Whales"]);
    expect(list.textContent).toBe("Old promo fans");
    expect(within(dlg).queryByRole("status")).toBeNull();
    expect(within(dlg).getByText(
      "Adds the link's fans to this OnlyFans list now. Fans who claim later are added when its figures are next read " +
      "from OnlyFans, about every hour. Changing it leaves fans already added in the old list.",
    )).toBeTruthy();
    choose(list, "VIP");
    expect(within(dlg).getByRole("status").textContent).toBe("Editing the list will not affect already-added fans.");
    choose(list, "None");
    expect(within(dlg).getByRole("status").textContent)
      .toBe("Once deleted, new subscribers will not be added to the list. Fans already added stay in it.");
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(relayPut).toHaveBeenCalledWith("/admin/link-meta", expect.objectContaining({
      of_id: 1, list_id: null, list_name: null,
    }), { cellAccountId: "1000001" }));
  });

  it("fills Avg CPC, Avg CPS and Avg ROI pooled over the links with a Promo cost, net or gross", async () => {
    ofResult.links[1] = { ...(ofResult.links[1] as object), promo_cost_cents: 5000 };
    renderWithProviders(<TrackingLinksPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Dashboard" }));
    const panel = screen.getByRole("tabpanel", { name: "Dashboard" });
    const value = (t: string) =>
      (within(panel).getByText(t).closest('[role="group"]') as HTMLElement).lastElementChild?.textContent;
    await waitFor(() => expect(value("Avg ROI")).toBe("229.20%"));
    expect(value("Avg CPC")).toBe("$1.50");
    expect(value("Avg CPS")).toBe("$12");
    fireEvent.click(within(panel).getByRole("switch", { name: "Show net earnings" }));
    expect(value("Avg ROI")).toBe("311.50%");
    choose(within(panel).getByRole("combobox", { name: "Source" }), "Twitter");
    for (const t of ["Avg CPC", "Avg CPS", "Avg ROI"]) expect(value(t), t).toBe("—");
  });

  it("marks Avg ROI partial when a link with a Promo cost has no earnings figure", async () => {
    ofResult.links[1] = { ...(ofResult.links[1] as object), promo_cost_cents: 5000 };
    earnings.links = [earnings.links[0]];
    renderWithProviders(<TrackingLinksPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Dashboard" }));
    const panel = screen.getByRole("tabpanel", { name: "Dashboard" });
    const val = () => (within(panel).getByText("Avg ROI").closest('[role="group"]') as HTMLElement).lastElementChild;
    await waitFor(() => expect(val()?.textContent).toBe("295.04% *"));
    expect(val()?.getAttribute("title")).toMatch(/^Partial/);
  });

  it("filters the Dashboard totals by Source", async () => {
    renderWithProviders(<TrackingLinksPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Dashboard" }));
    const panel = screen.getByRole("tabpanel", { name: "Dashboard" });
    const clicks = () => (within(panel).getByText("Total clicks").closest('[role="group"]') as HTMLElement).lastElementChild?.textContent;
    await waitFor(() => expect(clicks()).toBe("200"));
    choose(within(panel).getByRole("combobox", { name: "Source" }), "Twitter");
    expect(clicks()).toBe("0");
  });
});

describe("the HB frame (page-parity ticket 11)", () => {
  it("draws the whole frame with no Creator: the filters, a disabled Create, the table's No data", async () => {
    relayGet.mockImplementation((path: string) => {
      const p = String(path);
      if (p === "/admin/accounts") return Promise.resolve({ accounts: [], active_account_id: null });
      return Promise.resolve({});
    });
    renderWithProviders(<TrackingLinksPage />);
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Creator" }).textContent).toContain("Creator"));
    expect(screen.queryByText("No account connected yet.")).toBeNull();
    expect(screen.getByPlaceholderText("Search tracking link name")).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "Source" })).toBeTruthy();
    expect((screen.getByRole("button", { name: "Create tracking link" }) as HTMLButtonElement).disabled).toBe(true);
    expect(await within(table()).findByText("No data")).toBeTruthy();
  });

  it("puts the page on the HB body and Create on the HB primary (the CTA orange)", async () => {
    await mount();
    expect(screen.getByRole("heading", { level: 1, name: "Tracking links" }).closest(".bg-hb-bg")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Create tracking link" }).classList.contains("bg-cta")).toBe(true);
    expect(screen.getByRole("button", { name: "Export" }).classList.contains("bg-cta")).toBe(false);
  });

  it("shows the bundle's reconnect state for a creator whose OnlyFans session is gone", async () => {
    relayGet.mockImplementation((path: string) => {
      const p = String(path);
      if (p === "/admin/accounts") return Promise.resolve({ accounts: [{ ...A, session_dead_at: "2026-10-01T00:00:00Z" }], active_account_id: null });
      if (p.startsWith("/admin/of-tracking-links")) return Promise.resolve({ links: [], username: null, url_verified: false, of_available: false });
      return Promise.resolve({});
    });
    renderWithProviders(<TrackingLinksPage />);
    expectInCapture("growth-tracking-links#68", "Relink OnlyFans account");
    expect(await screen.findByText("Creator's OnlyFans account is disconnected from Infloww")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Relink OnlyFans account" }).getAttribute("href")).toBe("/creators");
    expect(screen.queryByText(/OnlyFans not reachable/)).toBeNull();
  });
});

describe("Tracking links copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["partial hint", partialHint, "onlyfans", "Partial: some transactions have no net figure from OnlyFans yet, so net is understated"],
    ["partial hint", partialHint, "privacy", "Partial: some transactions have no net figure from privacy.com.br yet, so net is understated"],
    ["last read", (p) => lastReadText(p, "10:51 PM"), "onlyfans", "Last read from OnlyFans at 10:51 PM"],
    ["last read", (p) => lastReadText(p, "10:51 PM"), "privacy", "Last read from privacy.com.br at 10:51 PM"],
    ["default unreachable", (p) => unreachableText(p), "onlyfans", "OnlyFans not reachable — showing nothing."],
    ["default unreachable", (p) => unreachableText(p), "privacy", "privacy.com.br not reachable — showing nothing."],
    ["total earnings partial", (p) => partialTitle(p)["Total earnings"], "onlyfans", "Partial: some links have no earnings figure, or net leaves out transactions OnlyFans has no net for yet"],
    ["total earnings partial", (p) => partialTitle(p)["Total earnings"], "privacy", "Partial: some links have no earnings figure, or net leaves out transactions privacy.com.br has no net for yet"],
    ["avg ROI partial", (p) => partialTitle(p)["Avg ROI"], "onlyfans", "Partial: some links with a Promo cost have no earnings figure, or net leaves out transactions OnlyFans has no net for yet"],
    ["avg ROI partial", (p) => partialTitle(p)["Avg ROI"], "privacy", "Partial: some links with a Promo cost have no earnings figure, or net leaves out transactions privacy.com.br has no net for yet"],
    ["promo cost note", promoCostNote, "onlyfans", "Kept here for Profit, CPC, CPS and ROI; not sent to OnlyFans."],
    ["promo cost note", promoCostNote, "privacy", "Kept here for Profit, CPC, CPS and ROI; not sent to privacy.com.br."],
    ["list help", listHelp, "onlyfans", "Adds the link's fans to this OnlyFans list now. Fans who claim later are added when its figures are next read from OnlyFans, about every hour. Changing it leaves fans already added in the old list."],
    ["list help", listHelp, "privacy", "Adds the link's fans to this privacy.com.br list now. Fans who claim later are added when its figures are next read from privacy.com.br, about every hour. Changing it leaves fans already added in the old list."],
    ["share note", shareFiguresNote, "onlyfans", "Once ready, the link can be viewed for the next 7 days. Its figures update each time this page reads the links from OnlyFans; while OnlyFans is not reachable they stay as last read."],
    ["share note", shareFiguresNote, "privacy", "Once ready, the link can be viewed for the next 7 days. Its figures update each time this page reads the links from privacy.com.br; while privacy.com.br is not reachable they stay as last read."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
