import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn() } };
});
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));
const ownerUser = vi.hoisted(() => ({ current: null as { user: { user_id: string } } | null }));
vi.mock("@/contexts/UserContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ownerUser.current,
}));
const { saveBlob } = vi.hoisted(() => ({ saveBlob: vi.fn() }));
vi.mock("@/lib/saveFile", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/saveFile")>()),
  saveBlob: (...a: unknown[]) => saveBlob(...a),
}));

import CompetitorReports from "@/components/home/CompetitorReports";
import { REFERRALS_FAILED, TOTAL_GROWTH_EXCL } from "@/components/home/netMissingNote";
import * as reportsMath from "@/components/home/reportsMath";
import { SUMMARY_TEXT } from "@/components/home/reportsMath";
import { TILE_ICON } from "@/components/home/tileIcons";
import { relay, RelayError } from "@/lib/relay";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { onNotice, type Notice } from "@/lib/notices";

const get = relay.get as unknown as Mock;
const APPLIED = { preferences: { tz: null, report_tz: "UTC", week_start: "monday" } };
const CREATOR = {
  account_id: "acc-1", display_name: "Creator A", currency: "USD",
  revenue_by_kind: { subscription: 15000, tip: 10000 }, pending_by_kind: {},
  total_revenue_cents: 25000, total_net_revenue_cents: 20000, net_missing_count: 0,
  pending_revenue_cents: 0, pending_clears_by: null, messages_sent: 0, ppv_conversions: 0,
  new_subs_count: 0, active_subs_count: 0, ltv_cents: null, arpu_cents: null,
};
const KIND_ROWS = [
  { kind: "subscription", total_cents: 15000, count: 1, net_cents: 12000 },
  { kind: "tip", total_cents: 10000, count: 1, net_cents: 8000 },
];

function relayWith(creators: unknown[], kindRows = KIND_ROWS, applied: unknown = APPLIED) {
  get.mockImplementation(async (path: string) => {
    if (path.startsWith("/admin/settings/applied")) return applied;
    if (path.startsWith("/admin/stats/per-model")) return { per_model: creators };
    if (path.startsWith("/admin/stats/revenue")) {
      const q = new URLSearchParams(path.split("?")[1]);
      if (q.get("group_by") === "day") return { rows: [{ day: "2026-10-12", total_cents: 25000, count: 2, net_cents: 20000, by_kind: kindRows }] };
      if (q.get("group_by") === "hour_of_week") return { rows: [{ weekday: 1, hour: 21, total_cents: 25000, count: 2, net_cents: 20000 }] };
      return { rows: kindRows };
    }
    return { rows: [] };
  });
}
function renderCard(ui = <CompetitorReports />) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return { ...render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>), client };
}
const revenueReads = () => get.mock.calls
  .map(([p]) => String(p))
  .filter((p) => p.startsWith("/admin/stats/revenue"))
  .map((p) => new URLSearchParams(p.split("?")[1]));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-10-16T12:00:00Z"));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  get.mockReset();
  window.history.replaceState(null, "", "/");
});

it("merges selected Creator revenue in Cells and degrades partially with failedCells if a selected Cell fails", async () => {
  const marker = document.createElement("meta");
  marker.name = "oi-cells";
  document.head.append(marker);
  resetCellFlagForTests();
  const accounts = ["acc-1", "acc-2", "acc-3"].map((account_id, i) => ({
    account_id, platform: "onlyfans", cell: `s0${i + 2}`,
  }));
  let fail = false;
  get.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return { actor: "owner", grant_gen: 1, placement_gen: 1, accounts, cells: accounts.map((a) => a.cell) };
    if (path.startsWith("/admin/settings/applied")) return APPLIED;
    if (path.startsWith("/admin/stats/per-model")) {
      return { per_model: accounts.filter((a) => a.cell === ctx?.cellId)
        .map((a) => ({ ...CREATOR, account_id: a.account_id, display_name: a.account_id })) };
    }
    if (path.startsWith("/admin/stats/revenue")) {
      const id = new URLSearchParams(path.split("?")[1]).get("account_id");
      if (id && !accounts.some((a) => a.account_id === id && a.cell === ctx?.cellId)) throw new Error("not_owner");
      if (id === "acc-2" && fail) throw new RelayError(500, { detail: "boom" });
      return { rows: id ? KIND_ROWS : [] };
    }
    return { rows: [] };
  });
  try {
    const { client } = renderCard();
    await screen.findByRole("cell", { name: "acc-3" });
    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    fireEvent.click(screen.getByRole("button", { name: /^Creator$/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: "acc-3" }));
    const selected = ["competitor", "revenue-kind", "acc-1,acc-2"];
    await waitFor(() => {
      const current = client.getQueriesData<{ rows: typeof KIND_ROWS }>({ queryKey: selected });
      expect(current.some(([, data]) => data?.rows.some((r) => r.kind === "subscription" && r.net_cents === 24000))).toBe(true);
    });
    fail = true;
    await act(async () => { await client.invalidateQueries({ queryKey: selected }); });
    await waitFor(() => {
      const current = client.getQueriesData<{ rows: typeof KIND_ROWS; failedCells?: string[] }>({ queryKey: selected });
      expect(current.some(([, data]) => data?.failedCells?.includes("s03") && data.rows.some((r) => r.kind === "subscription" && r.net_cents === 12000))).toBe(true);
    });
    expect(screen.getByText(/Partial data · s03 unavailable/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Export" })).toBeDisabled();
  } finally {
    cleanup();
    forgetCellMap();
    marker.remove();
    resetCellFlagForTests();
  }
});

it("locks the Creator picker while a Cell's roster is missing, so no deselect can drop that Cell's Creators", async () => {
  const marker = document.createElement("meta");
  marker.name = "oi-cells";
  document.head.append(marker);
  resetCellFlagForTests();
  const accounts = ["acc-1", "acc-2", "acc-3"].map((account_id, i) => ({
    account_id, platform: "onlyfans", cell: `s0${i + 2}`,
  }));
  get.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return { actor: "owner", grant_gen: 1, placement_gen: 1, accounts, cells: accounts.map((a) => a.cell) };
    if (path.startsWith("/admin/settings/applied")) return APPLIED;
    if (path.startsWith("/admin/stats/per-model")) {
      if (ctx?.cellId === "s03") throw new RelayError(500, { detail: "boom" });
      return { per_model: accounts.filter((a) => a.cell === ctx?.cellId)
        .map((a) => ({ ...CREATOR, account_id: a.account_id, display_name: a.account_id })) };
    }
    if (path.startsWith("/admin/stats/revenue")) return { rows: KIND_ROWS };
    return { rows: [] };
  });
  try {
    renderCard();
    await screen.findByRole("cell", { name: "acc-3" });
    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    const filters = screen.getByRole("group", { name: "Additional filters" });
    expect(within(filters).getByText(/Partial data · s03 unavailable/)).toBeTruthy();
    expect(within(filters).queryByRole("button", { name: /^Creator$/ })).toBeNull();
  } finally {
    cleanup();
    forgetCellMap();
    marker.remove();
    resetCellFlagForTests();
  }
});

it("rejects 403/409 in multi-Creator revenueQuery and rejects when a selected Creator is missing from the Cell map", async () => {
  const marker = document.createElement("meta");
  marker.name = "oi-cells";
  document.head.append(marker);
  resetCellFlagForTests();
  let mapAccounts = ["acc-1", "acc-2", "acc-3"].map((account_id, i) => ({
    account_id, platform: "onlyfans", cell: `s0${i + 2}`,
  }));
  let mode: "ok" | "forbid" | "drop" = "ok";
  get.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") {
      const active = mode === "drop" ? mapAccounts.filter((a) => a.account_id !== "acc-2") : mapAccounts;
      return { actor: "owner", grant_gen: mode === "drop" ? 2 : 1, placement_gen: 1, accounts: active, cells: active.map((a) => a.cell) };
    }
    if (path.startsWith("/admin/settings/applied")) return APPLIED;
    if (path.startsWith("/admin/stats/per-model")) {
      return { per_model: mapAccounts.filter((a) => a.cell === ctx?.cellId)
        .map((a) => ({ ...CREATOR, account_id: a.account_id, display_name: a.account_id })) };
    }
    if (path.startsWith("/admin/stats/revenue")) {
      const id = new URLSearchParams(path.split("?")[1]).get("account_id");
      if (id === "acc-2" && mode === "forbid") throw new RelayError(403, { error: "forbidden" });
      return { rows: id ? KIND_ROWS : [] };
    }
    return { rows: [] };
  });
  try {
    const { client } = renderCard();
    await screen.findByRole("cell", { name: "acc-3" });
    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    fireEvent.click(screen.getByRole("button", { name: /^Creator$/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: "acc-3" }));
    const selected = ["competitor", "revenue-kind", "acc-1,acc-2"];
    await waitFor(() => {
      const current = client.getQueriesData<{ rows: typeof KIND_ROWS }>({ queryKey: selected });
      expect(current.some(([, data]) => data?.rows.length)).toBe(true);
    });
    mode = "forbid";
    await act(async () => { await client.invalidateQueries({ queryKey: selected }); });
    await waitFor(() => {
      const states = client.getQueryCache().findAll({ queryKey: selected }).map((q) => q.state);
      expect(states.some((s) => s.status === "error" && (s.error as RelayError)?.status === 403)).toBe(true);
    });
    mode = "drop";
    forgetCellMap();
    await act(async () => { await client.invalidateQueries({ queryKey: selected }); });
    await waitFor(() => {
      const states = client.getQueryCache().findAll({ queryKey: selected }).map((q) => q.state);
      expect(states.some((s) => s.status === "error" && String(s.error).includes("Selected Creator missing from Cell map"))).toBe(true);
    });
  } finally {
    cleanup();
    forgetCellMap();
    marker.remove();
    resetCellFlagForTests();
  }
});

it("avoids 'unavailable for 0 creators' on referrals failedCells and surfaces prior/referrals failedCells", async () => {
  get.mockImplementation(async (path: string) => {
    if (path.startsWith("/admin/settings/applied")) return APPLIED;
    if (path.startsWith("/admin/stats/per-model")) return { per_model: [CREATOR] };
    if (path.startsWith("/admin/stats/referrals")) return { rows: [], unavailable: [], failedCells: ["s04"] };
    if (path.startsWith("/admin/stats/revenue")) {
      const qs = new URLSearchParams(path.split("?")[1]);
      if (qs.get("from")?.startsWith("2026-08")) return { rows: KIND_ROWS, failedCells: ["s05"] };
      return { rows: KIND_ROWS };
    }
    return { rows: [] };
  });
  renderCard();
  await waitFor(() => expect(screen.getByText(/Partial data · s05, s04 unavailable|Partial data · s04, s05 unavailable/)).toBeTruthy());
  expect(screen.queryByText(/unavailable for 0 creators/i)).toBeNull();
});

describe("CompetitorReports labels", () => {
  it("renders Earnings by channel among the Overview sections, with no Inflowwww extra title", async () => {
    get.mockImplementation(async (path: string) =>
      path.startsWith("/admin/settings/applied")
        ? { preferences: { tz: null, report_tz: null, week_start: "monday" } }
        : { rows: [], per_model: [] });
    renderCard();
    const channel = await screen.findByRole("heading", { name: "Earnings by channel" });
    const trends = screen.getByRole("heading", { name: "Earnings trends" });
    const breakdown = screen.getByRole("heading", { name: "Earnings breakdown" });
    expect(trends.compareDocumentPosition(channel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(channel.compareDocumentPosition(breakdown) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(channel.closest('[title="Inflowwww extra"]')).toBeNull();
  });
  it("shows the Earnings breakdown heading and an Hour | Day | Week | Month switch on the shared granularity", async () => {
    relayWith([CREATOR]);
    renderCard();
    const breakdown = await screen.findByRole("heading", { name: "Earnings breakdown" });
    expect(breakdown).not.toHaveClass("sr-only");
    const trends = screen.getByRole("group", { name: "Earnings trends shown by" });
    const channel = screen.getByRole("group", { name: "Earnings by channel shown by" });
    const btn = (g: HTMLElement, name: string) => within(g).getByRole("button", { name });
    expect(within(trends).getAllByRole("button").map((b) => b.textContent)).toEqual(["Hour", "Day", "Week", "Month"]);
    expect(btn(trends, "Day")).toHaveAttribute("aria-pressed", "true");
    expect(btn(trends, "Hour")).toBeDisabled();
    expect(btn(trends, "Month")).toBeDisabled();
    fireEvent.click(btn(trends, "Week"));
    expect(btn(trends, "Week")).toHaveAttribute("aria-pressed", "true");
    expect(btn(channel, "Week")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("combobox", { name: "Shown by" })).toHaveValue("week");
  });
});

describe("CompetitorReports Left creators tab", () => {
  afterEach(() => { ownerUser.current = null; });

  it("sits next to Creator performance for owners and lists left Creators without the date controls", async () => {
    ownerUser.current = { user: { user_id: "u1" } };
    relayWith([], KIND_ROWS, { ...APPLIED, sales_archive: true });
    renderCard(<CompetitorReports frame="page" />);
    const tab = await screen.findByRole("tab", { name: "Left creators" });
    const tabs = screen.getAllByRole("tab").map((t) => t.textContent);
    expect(tabs).toEqual(["Overview", "Creator performance", "Left creators"]);
    fireEvent.click(tab);
    expect(await screen.findByText("No left or disconnected Creators.")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Report controls" })).toBeNull();
  });

  it("is hidden for chatters and when left-creator sales is off", async () => {
    relayWith([], KIND_ROWS, { ...APPLIED, sales_archive: true });
    renderCard();
    await screen.findByRole("tab", { name: "Creator performance" });
    expect(screen.queryByRole("tab", { name: "Left creators" })).toBeNull();
    cleanup();
    ownerUser.current = { user: { user_id: "u1" } };
    relayWith([]);
    renderCard();
    await screen.findByRole("tab", { name: "Creator performance" });
    expect(screen.queryByRole("tab", { name: "Left creators" })).toBeNull();
  });

  it("?tab=left without the Left creators tab falls back to Overview, controls shown", async () => {
    window.history.replaceState(null, "", "/?tab=left");
    try {
      relayWith([], KIND_ROWS, { ...APPLIED, sales_archive: true });
      renderCard();
      const overview = await screen.findByRole("tab", { name: "Overview" });
      await waitFor(() => expect(overview.getAttribute("aria-selected")).toBe("true"));
      expect(screen.getByRole("group", { name: "Report controls" })).toBeTruthy();
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });
});

describe("CompetitorReports frame (#41)", () => {
  it("lies flush on the page with frame=page, and keeps the bordered card for the Dashboard's embed", async () => {
    relayWith([]);
    const page = renderCard(<CompetitorReports frame="page" />);
    await screen.findByRole("heading", { name: "Creator reports" });
    const pageRoot = page.container.firstElementChild as HTMLElement;
    expect(pageRoot.className).not.toMatch(/\bborder\b/);
    expect(pageRoot.style.background).toBe("");
    cleanup();

    const card = renderCard();
    await screen.findByRole("heading", { name: "Creator reports" });
    const cardRoot = card.container.firstElementChild as HTMLElement;
    expect(cardRoot.className).toMatch(/\bborder\b/);
    expect(cardRoot.style.background).toBe("var(--color-panel)");
    expect(cardRoot.className).not.toMatch(/overflow-hidden/);
  });
});

describe("CompetitorReports defaults (#21 to #24, #33)", () => {
  it("opens with Show net earnings on, the net read asked for", async () => {
    relayWith([CREATOR]);
    renderCard();
    expect(await screen.findByRole("combobox", { name: "Earnings basis" })).toHaveValue("net");
    await waitFor(() => expect(revenueReads().length).toBeGreaterThan(0));
    expect(revenueReads().every((q) => q.get("include_net") === "true")).toBe(true);
  });

  it("changes the revenue basis and keeps secondary controls behind Filters", async () => {
    relayWith([CREATOR]);
    renderCard();
    const basis = await screen.findByRole("combobox", { name: "Earnings basis" });
    await waitFor(() => expect(revenueReads().length).toBeGreaterThan(0));
    get.mockClear();
    fireEvent.change(basis, { target: { value: "gross" } });
    await waitFor(() => expect(revenueReads().some((q) => !q.has("include_net"))).toBe(true));
    expect(screen.queryByRole("button", { name: "Reset" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    expect(screen.queryByRole("button", { name: "Creator tag" })).toBeNull();
    expect(screen.getByRole("button", { name: "Reset" })).toBeVisible();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("group", { name: "Additional filters" })).not.toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Shown by" })).toHaveValue("day");
  });

  it("opens on the last 30 days through today, in the report time zone", async () => {
    relayWith([CREATOR]);
    renderCard();
    const pill = await screen.findByRole("button", { name: "Date range" });
    expect(pill).toHaveTextContent("Sep 17, 2026");
    expect(pill).toHaveTextContent("Oct 16, 2026");
    await waitFor(() => expect(revenueReads().length).toBeGreaterThan(0));
    const window = revenueReads().find((q) => q.get("group_by") === "day")!;
    expect(window.get("from")).toBe("2026-09-17T00:00:00.000Z");
    expect(window.get("to")).toBe("2026-10-16T23:59:59.999Z");
  });

  it("offers the bundle's presets and bounds, and Reset goes back to the last 30 days", async () => {
    relayWith([CREATOR]);
    renderCard();
    const pill = await screen.findByRole("button", { name: "Date range" });
    fireEvent.click(pill);
    const presets = screen.getByRole("group", { name: "Date presets" });
    expect(within(presets).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Custom", "Last 7 days", "Last 30 days", "Last 90 days", "Last 365 days", "2026",
      "October", "September", "August", "July", "June", "May",
    ]);
    expect(screen.getByLabelText("From date")).toHaveAttribute("min", "2025-10-16");
    expect(screen.getByLabelText("To date")).toHaveAttribute("max", "2026-10-18");

    const pick = (name: string) => fireEvent.click(within(presets).getByRole("button", { name }));
    pick("Last 30 days");
    expect(pill).toHaveTextContent("Sep 17, 2026");
    expect(pill).toHaveTextContent("Oct 16, 2026");
    pick("2026");
    expect(pill).toHaveTextContent("Jan 1, 2026");
    expect(pill).toHaveTextContent("Oct 16, 2026");
    pick("October");
    expect(pill).toHaveTextContent("Oct 1, 2026");
    expect(pill).toHaveTextContent("Oct 16, 2026");
    pick("September");
    expect(pill).toHaveTextContent("Sep 1, 2026");
    expect(pill).toHaveTextContent("Sep 30, 2026");
    expect(within(presets).getByRole("button", { name: "September" })).toHaveAttribute("aria-pressed", "true");
    pick("Custom");
    expect(pill).toHaveTextContent("Sep 1, 2026");
    expect(pill).toHaveTextContent("Sep 30, 2026");
    expect(within(presets).getByRole("button", { name: "Custom" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(pill).toHaveTextContent("Sep 17, 2026");
    expect(pill).toHaveTextContent("Oct 16, 2026");
  });
});

describe("CompetitorReports states (#58)", () => {
  it("colours each channel tile's icon from the Dashboard's one map (#5)", async () => {
    relayWith([CREATOR]);
    renderCard();
    const tile = async (name: string) => (await screen.findAllByRole("group", { name }))[0];
    for (const [name, key] of [["Subscriptions", "subscriptions"], ["Posts", "posts"], ["Messages", "messages"],
      ["Tips", "tips"], ["Referrals", "referrals"], ["Chargebacks", "chargebacks"]] as const) {
      const icon = (await tile(name)).querySelector("dt svg")!;
      expect((icon as SVGElement).style.color).toBe(`rgb(${TILE_ICON[key].rgb})`);
    }
    expect(((await tile("Total earnings")).querySelector("dt svg") as SVGElement).style.color).toBe("");
  });

  it("prints $0 tiles with no Creator, and no Clone wording", async () => {
    get.mockImplementation(async (path: string) =>
      path.startsWith("/admin/settings/applied") ? APPLIED : { rows: [], per_model: [] });
    renderCard();
    const [total] = await screen.findAllByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$0"));
    expect(screen.getByRole("group", { name: "Subscriptions" })).toHaveTextContent("$0");
    expect(screen.queryByText("No creators in this selection")).toBeNull();
  });

  it("labels the loading and error texts as ours", async () => {
    get.mockImplementation((path: string) =>
      path.startsWith("/admin/settings/applied") ? Promise.resolve(APPLIED) : new Promise(() => {}));
    renderCard();
    const loading = await screen.findByText("Loading…", { selector: "p" });
    expect(loading).toHaveAttribute("title", "Inflowwww extra");
    expect(screen.getByText("Loading earnings trend…").closest('[title="Inflowwww extra"]')).not.toBeNull();
    cleanup();

    get.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/settings/applied")) return APPLIED;
      throw new Error("boom");
    });
    renderCard();
    const error = await screen.findByText("Earnings data unavailable");
    expect(error).toHaveAttribute("title", "Inflowwww extra");
    expect(screen.getByText("Earnings trend unavailable").closest('[title="Inflowwww extra"]')).not.toBeNull();
    expect(screen.getByText("Creator statistics unavailable").closest('[title="Inflowwww extra"]')).not.toBeNull();
  });
});

describe("CompetitorReports statistics header (#108)", () => {
  it("keeps the header in view under the top bar, scrolled with the body", async () => {
    relayWith([CREATOR]);
    renderCard();
    const table = await screen.findByRole("table");
    await within(table).findByRole("cell", { name: "Creator A" });
    const [head, body] = within(table).getAllByRole("rowgroup");
    expect(within(head).getByRole("columnheader", { name: "Creator" })).toBeInTheDocument();
    expect(head.style.position).toBe("sticky");
    expect(head.style.top).toBe("calc(var(--shell-top, 3.5rem) + var(--report-toolbar-h, 0px))");
    body.scrollLeft = 120;
    fireEvent.scroll(body);
    expect(head.scrollLeft).toBe(120);
  });
});

describe("CompetitorReports Creator performance (#161, #164, #166, #167)", () => {
  async function openPerformance() {
    relayWith([CREATOR]);
    renderCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
  }

  it("draws 25px bars with their labels 16px off the axis", async () => {
    await openPerformance();
    const section = screen.getByRole("heading", { name: "Earnings", level: 3 }).closest("section")!;
    const bar = await within(section).findByRole("img", { name: /^Oct 12: / });
    expect(bar.tagName.toLowerCase()).toBe("rect");
    expect(bar).not.toHaveAttribute("rx");
    expect(Number(bar.getAttribute("width"))).toBeCloseTo(25, 5);
    const label = within(section).getByText("Sep 17", { selector: "text" });
    expect(Number(label.getAttribute("y"))).toBe(306 + 16 + 11);
  });

  it("draws the donut 180px high, 35px down, its ring 69% to 80%, in the bundle's slice colours", async () => {
    await openPerformance();
    const section = screen.getByRole("heading", { name: "Earnings breakdown", level: 3 }).closest("section")!;
    const donut = await within(section).findByRole("img", { name: "Earnings breakdown chart" });
    expect(donut.getAttribute("class")).toContain("h-[180px]");
    expect(donut.parentElement!.getAttribute("class")).toContain("mt-[35px]");
    const rings = donut.querySelectorAll("circle");
    expect(Number(rings[0].getAttribute("r"))).toBeCloseTo(67.05, 5);
    expect(Number(rings[0].getAttribute("stroke-width"))).toBeCloseTo(9.9, 5);
    expect([...rings].slice(1).map((c) => c.getAttribute("stroke"))).toEqual(["#3467ff", "#2ad4ac"]);
    const legend = within(section).getByRole("list", { name: "Earnings breakdown legend" });
    const title = within(legend).getByText("Subscription");
    expect(title.className).toContain("tracking-[0.15px]");
    expect((title.firstElementChild as HTMLElement).style.background).toBe("rgb(52, 103, 255)");
  });

  it("a failed Export CSV shows the save error as a notice", async () => {
    saveBlob.mockReset().mockRejectedValue(new Error("Couldn't save creator-performance.csv"));
    const notices: Notice[] = [];
    const stop = onNotice((n) => notices.push(n));
    try {
      await openPerformance();
      const button = await screen.findByRole("button", { name: "Export CSV" });
      await waitFor(() => expect(button).toBeEnabled());
      fireEvent.click(button);
      await waitFor(() => expect(notices.map((n) => n.text)).toEqual(["Couldn't save creator-performance.csv"]));
      expect(saveBlob).toHaveBeenCalledWith(expect.stringMatching(/^creator-performance_.*\.csv$/), expect.any(Blob));
    } finally {
      stop();
    }
  });

  it("shows each growth row's count before its change", async () => {
    await openPerformance();
    const growth = await screen.findByRole("list", { name: "Earnings growth" });
    const subs = await within(growth).findByText("Subscription");
    await waitFor(() => expect(subs.closest("li")).toHaveTextContent(/^\$120(?!\.)/));
  });
});

describe("CompetitorReports tracking (#53)", () => {
  it("applies Text$5's letter spacing to the tiles and the stat cards", async () => {
    relayWith([CREATOR]);
    renderCard();
    const [total] = await screen.findAllByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$200"));
    const [title, value, growth] = [...total.children] as HTMLElement[];
    expect(title.className).toContain("tracking-[0.034px]");
    expect(value.className).toContain("tracking-[0.128px]");
    expect(growth.className).toContain("tracking-[0.034px]");
    const [sTitle, sValue] = [...screen.getByRole("group", { name: "Subscriptions" }).children] as HTMLElement[];
    expect(sTitle.className).toContain("tracking-[0.032px]");
    expect(sValue.className).toContain("tracking-[0.098px]");
    const cards = screen.getByRole("list", { name: "Creator statistics cards" });
    const [label, card] = [...within(cards).getByRole("group", { name: "Creators" }).children] as HTMLElement[];
    expect(label.className).toContain("tracking-[0.032px]");
    expect(card.className).toContain("tracking-[0.128px]");
  });
});

describe("CompetitorReports one currency per view (Cells)", () => {
  const withReads = (fn: (path: string, q: URLSearchParams, out: Record<string, unknown>) => unknown) => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => fn(path, new URLSearchParams(path.split("?")[1] ?? ""), await base(path)));
  };
  it("an EUR Cell's sales and an OnlyFans Cell's USD referrals: Total counts the USD only, the EUR beside it", async () => {
    withReads((path, q, out) => (path.startsWith("/admin/stats/referrals")
      ? { rows: [{ account_id: "acc-1", total_cents: 5000, by_day: [{ day: "2026-10-12", cents: 5000 }] }] }
      : path.startsWith("/admin/stats/revenue") && !q.has("status") ? { ...out, currency: "EUR" } : out));
    renderCard();
    const [total] = await screen.findAllByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$50"));
    expect(within(total).getByTitle(/Other currencies/)).toHaveTextContent("€200.00");
    expect(total).not.toHaveTextContent("€250");
  });
  it("$ now against € the window before: no growth %", async () => {
    withReads((path, q, out) => (path.startsWith("/admin/stats/revenue") && q.get("from")?.startsWith("2026-08-18")
      ? { rows: KIND_ROWS.map((r) => ({ ...r, total_cents: r.total_cents / 2, net_cents: r.net_cents / 2 })), currency: "EUR" } : out));
    renderCard();
    const [total] = await screen.findAllByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$200"));
    expect(total.children[2]).toHaveTextContent(/^-$/);
  });
});

describe("CompetitorReports growth against a window with unknown days", () => {
  it("shows - when the window before holds days the relay has no figure for, else the change", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    const half = KIND_ROWS.map((r) => ({ ...r, total_cents: r.total_cents / 2, net_cents: r.net_cents / 2 }));
    let missing = 3;
    get.mockImplementation(async (path: string) => {
      const q = new URLSearchParams(path.split("?")[1] ?? "");
      if (path.startsWith("/admin/stats/revenue") && q.get("group_by") === "kind" && q.get("from")?.startsWith("2026-08-18"))
        return { rows: half, history_missing_days: missing };
      return base(path);
    });
    const growthOfTotal = async () => {
      const [total] = await screen.findAllByRole("group", { name: "Total earnings" });
      await waitFor(() => expect(total).toHaveTextContent("$200"));
      return total.children[2] as HTMLElement;
    };
    renderCard();
    await waitFor(async () => expect(await growthOfTotal()).toHaveTextContent(/^-$/));
    cleanup();
    missing = 0;
    renderCard();
    await waitFor(async () => expect(await growthOfTotal()).toHaveTextContent("100.00%"));
  });
});

describe("CompetitorReports Creator statistics across currencies", () => {
  it("USD cards count USD Creators only, other currencies sit beside them, never added in", async () => {
    const eur = { ...CREATOR, account_id: "acc-2", display_name: "Creator E", currency: "EUR",
      revenue_by_kind: { tip: 261 }, total_revenue_cents: 261, total_net_revenue_cents: 209 };
    relayWith([CREATOR, eur]);
    renderCard();
    const cards = await screen.findByRole("list", { name: "Creator statistics cards" });
    const total = within(cards).getByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$200"));
    expect(within(total).getByTitle(/Other currencies/)).toHaveTextContent("€2.09");
  });

  it("one non-USD Creator's revenue reads in its currency on the Overview tiles and the Performance chart", async () => {
    const eur = { ...CREATOR, currency: "EUR" };
    relayWith([eur]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => {
      const out = await base(path);
      return path.startsWith("/admin/stats/revenue") ? { ...out, currency: "EUR" } : out;
    });
    renderCard();
    const [total] = await screen.findAllByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("€200.00"));
    expect(screen.getAllByRole("group", { name: "Tips" })[0]).toHaveTextContent("€80.00");
    fireEvent.click(screen.getByRole("tab", { name: "Creator performance" }));
    const section = screen.getByRole("heading", { name: "Earnings", level: 3 }).closest("section")!;
    expect(await within(section).findByRole("img", { name: "Oct 12: €200.00" })).toBeTruthy();
  });

  it("one EUR Creator: the statistics cards total in EUR, nothing left under them", async () => {
    relayWith([{ ...CREATOR, currency: "EUR" }]);
    renderCard();
    const cards = await screen.findByRole("list", { name: "Creator statistics cards" });
    const total = within(cards).getByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("€200.00"));
    expect(within(total).queryByTitle(/Other currencies/)).toBeNull();
  });
});

describe("CompetitorReports referrals (#50, #75)", () => {
  it("adds OnlyFans' referrals as a channel, into Total, and names the Creators it could not read", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => path.startsWith("/admin/stats/referrals")
      ? { rows: [{ account_id: "acc-1", total_cents: 1000, by_day: [{ day: "2026-10-12", cents: 1000 }] }], unavailable: ["acc-2"] }
      : base(path));
    renderCard();
    const summary = await screen.findByRole("heading", { name: "Earnings summary" });
    const card = summary.closest("section")!;
    await waitFor(() => expect(within(card).getByRole("group", { name: "Total earnings" })).toHaveTextContent("$210"));
    expect(within(card).getByRole("group", { name: "Referrals" })).toHaveTextContent("$10");
    expect(screen.getByText(/Referrals from OnlyFans are unavailable for 1 creator/)).toHaveAttribute("title", "Inflowwww extra");
    const read = get.mock.calls.map(([p]) => String(p)).find((p) => p.startsWith("/admin/stats/referrals"))!;
    expect(Object.fromEntries(new URLSearchParams(read.split("?")[1]))).toEqual({ from: "2026-09-17", to: "2026-10-16" });
  });
});

describe("CompetitorReports referrals that could not be read (#6, #19)", () => {
  const summaryCard = async () => (await screen.findByRole("heading", { name: "Earnings summary" })).closest("section")!;
  const growthOf = (tile: HTMLElement) => tile.children[2] as HTMLElement;

  it.each([
    ["the read fails", () => { throw new Error("OnlyFans down"); }],
    ["every Creator fails", () => ({ rows: [], unavailable: ["acc-1"] })],
  ])("when %s, Referrals shows -, not $0, and Total is marked partial with its growth excl. referrals", async (_n, answer) => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => (path.startsWith("/admin/stats/referrals") ? answer() : base(path)));
    renderCard();
    const card = await summaryCard();
    const total = within(card).getByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$200"));
    const referrals = within(card).getByRole("group", { name: "Referrals" });
    await waitFor(() => expect(referrals.children[1]).toHaveTextContent(/^-$/));
    expect(referrals).toHaveAttribute("title", "OnlyFans referrals are unavailable for this period");
    expect(total.querySelector("[data-partial]")).toHaveTextContent("*");
    await waitFor(() => expect(growthOf(total)).toHaveTextContent(/^0\.00%$/));
    expect(growthOf(total)).toHaveAttribute("title", TOTAL_GROWTH_EXCL);
    expect(growthOf(referrals)).toHaveTextContent(/^-$/);
  });

  it("when only the window before's referrals fail, Total grows like for like without referrals and Referrals shows -", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => {
      if (!path.startsWith("/admin/stats/referrals")) return base(path);
      if (path.includes("from=2026-08-18")) throw new Error("OnlyFans down");
      return { rows: [{ account_id: "acc-1", total_cents: 1000, by_day: [] }], unavailable: [] };
    });
    renderCard();
    const card = await summaryCard();
    const total = within(card).getByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$210"));
    const referrals = within(card).getByRole("group", { name: "Referrals" });
    await waitFor(() => expect(growthOf(within(card).getByRole("group", { name: "Subscriptions" }))).toHaveTextContent("0.00%"));
    await waitFor(() => expect(growthOf(total)).toHaveAttribute("title", TOTAL_GROWTH_EXCL));
    expect(growthOf(total)).toHaveTextContent(/^0\.00%$/);
    expect(growthOf(referrals)).toHaveTextContent(/^-$/);
    expect(total.querySelector("[data-partial]")).toBeNull();
    expect(growthOf(within(card).getByRole("group", { name: "Subscriptions" }))).toHaveTextContent("0.00%");
  });

  it("while the window before's referrals are still in flight, Total's growth is - and claims no failure (#35)", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => {
      if (!path.startsWith("/admin/stats/referrals")) return base(path);
      if (path.includes("from=2026-08-18")) return new Promise(() => {});
      return { rows: [{ account_id: "acc-1", total_cents: 1000, by_day: [] }], unavailable: [] };
    });
    renderCard();
    const card = await summaryCard();
    const total = within(card).getByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$210"));
    await waitFor(() => expect(growthOf(within(card).getByRole("group", { name: "Subscriptions" }))).toHaveTextContent("0.00%"));
    expect(growthOf(total)).toHaveTextContent(/^-$/);
    expect(growthOf(total)).not.toHaveAttribute("title");
    expect(growthOf(within(card).getByRole("group", { name: "Referrals" }))).toHaveTextContent(/^-$/);
    expect(total.querySelector("[data-partial]")).toBeNull();
  });

  it("while the referrals read is in flight, Referrals waits (-, no failure title) and Total shows the sales (#41)", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => (path.startsWith("/admin/stats/referrals") ? new Promise(() => {}) : base(path)));
    renderCard();
    const card = await summaryCard();
    const total = within(card).getByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$200"));
    const referrals = within(card).getByRole("group", { name: "Referrals" });
    expect(referrals.children[1]).toHaveTextContent(/^-$/);
    expect(referrals).not.toHaveAttribute("title");
    expect(total.querySelector("[data-partial]")).toBeNull();
  });

  it("referrals that answered, then failed on a refetch, count nowhere: Referrals -, Total the sales alone (#43)", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    let failing = false;
    get.mockImplementation(async (path: string) => {
      if (!path.startsWith("/admin/stats/referrals")) return base(path);
      if (failing) throw new Error("OnlyFans down");
      return { rows: [{ account_id: "acc-1", total_cents: 1000, by_day: [] }], unavailable: [] };
    });
    const { client } = renderCard();
    const card = await summaryCard();
    const total = within(card).getByRole("group", { name: "Total earnings" });
    await waitFor(() => expect(total).toHaveTextContent("$210"));
    failing = true;
    await act(() => client.refetchQueries({ queryKey: ["stats", "referrals"] }));
    await waitFor(() => expect(total).toHaveTextContent("$200"));
    const referrals = within(card).getByRole("group", { name: "Referrals" });
    expect(referrals.children[1]).toHaveTextContent(/^-$/);
    expect(referrals).toHaveAttribute("title", REFERRALS_FAILED);
    expect(total.querySelector("[data-partial]")).toHaveTextContent("*");
  });

  it("Creator performance: a failed referrals read shows Referrals -, not $0 or 0.00% (#43)", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/stats/referrals")) throw new Error("OnlyFans down");
      return base(path);
    });
    renderCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    const growth = await screen.findByRole("list", { name: "Earnings growth" });
    const subs = await within(growth).findByText("Subscription");
    await waitFor(() => expect(subs.closest("li")).toHaveTextContent(/^\$120(?!\.)/));
    const refs = within(growth).getByText("Referrals").closest("li")!;
    expect(refs).toHaveTextContent(/^--Referrals$/);
    const legend = screen.getByRole("list", { name: "Earnings breakdown legend" });
    expect(within(legend).getByText("Referrals").closest("li")).toHaveTextContent(/^Referrals--$/);
  });

  it("Creator performance: referrals in flight show Referrals -, no failure claimed on its chart (#45)", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => (path.startsWith("/admin/stats/referrals") ? new Promise(() => {}) : base(path)));
    renderCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    const growth = await screen.findByRole("list", { name: "Earnings growth" });
    const subs = await within(growth).findByText("Subscription");
    await waitFor(() => expect(subs.closest("li")).toHaveTextContent(/^\$120(?!\.)/));
    expect(within(growth).getByText("Referrals").closest("li")).toHaveTextContent(/^--Referrals$/);
    const legend = screen.getByRole("list", { name: "Earnings breakdown legend" });
    expect(within(legend).getByText("Referrals").closest("li")).toHaveTextContent(/^Referrals--$/);
    expect(screen.queryByText(REFERRALS_FAILED)).toBeNull();
  });

  const channelCard = async () => (await screen.findByRole("heading", { name: "Earnings by channel" })).closest("section")!;
  const pickOnlyReferrals = async (card: HTMLElement) => {
    fireEvent.click(within(card).getByRole("button", { name: "Channels" }));
    fireEvent.click(within(card).getByRole("checkbox", { name: "Referrals" }));
  };

  it("Overview: referrals in flight draw no Referrals line; picked alone, the chart says Loading, not empty axes (#45)", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => (path.startsWith("/admin/stats/referrals") ? new Promise(() => {}) : base(path)));
    renderCard();
    const card = await channelCard();
    await waitFor(() => expect(within(card).getByRole("img", { name: "Subscription" })).toBeInTheDocument());
    expect(within(card).queryByRole("img", { name: "Referrals" })).toBeNull();
    await pickOnlyReferrals(card);
    expect(within(card).queryByTestId("chart-hover")).toBeNull();
    expect(within(card).getByText(SUMMARY_TEXT.loading)).toBeInTheDocument();
  });

  it("Overview: referrals failed, picked alone, the chart names the failure (#45)", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/stats/referrals")) throw new Error("OnlyFans down");
      return base(path);
    });
    renderCard();
    const card = await channelCard();
    await waitFor(() => expect(within(card).getByRole("img", { name: "Subscription" })).toBeInTheDocument());
    await pickOnlyReferrals(card);
    expect(within(card).queryByTestId("chart-hover")).toBeNull();
    expect(within(card).getByText(REFERRALS_FAILED)).toBeInTheDocument();
  });
});

describe("CompetitorReports reversals (#101, #122, #170)", () => {
  it("sums the per-model read's refunds into Refunded and the ledger, net while net is on", async () => {
    relayWith([{ ...CREATOR, refunded_cents: 5000, refunded_net_cents: 4000 }]);
    renderCard();
    const cards = await screen.findByRole("list", { name: "Creator statistics cards" });
    await waitFor(() => expect(within(cards).getByRole("group", { name: "Refunded" })).toHaveTextContent("$40"));
    await waitFor(() => expect(screen.getByRole("group", { name: "Refunds" })).toHaveTextContent("$50"));
  });

  it("charts the picked Creator's reversed days under Chargebacks", async () => {
    relayWith([CREATOR]);
    renderCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    await waitFor(() => expect(revenueReads().some((q) => q.get("status") === "reversed" && q.get("account_id") === "acc-1")).toBe(true));
    const chart = await screen.findByRole("img", { name: "Chargebacks chart" });
    expect(await within(chart).findByRole("img", { name: /^Oct 12: \$/ })).toBeInTheDocument();
  });

  it("an EUR-only reversal beside USD earnings: Chargebacks stays USD, the EUR beside it, never added", async () => {
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => {
      const out = await base(path);
      return path.includes("status=reversed") ? { ...out, currency: "EUR" } : out;
    });
    renderCard();
    const [cb] = await screen.findAllByRole("group", { name: "Chargebacks" });
    await waitFor(() => expect(cb).toHaveTextContent("$0"));
    expect(within(cb).getByTitle(/Other currencies/)).toHaveTextContent("€200.00");
    expect(screen.getAllByRole("group", { name: "Total earnings" })[0]).toHaveTextContent("$200");
  });

  it("draws the Earnings heatmap from the weekday x hour read, its hottest slot #3467FF", async () => {
    relayWith([CREATOR]);
    renderCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    const chart = await screen.findByRole("img", { name: "Earnings heatmap chart" });
    const hot = await within(chart).findByRole("img", { name: "Mon 9 PM: $200" });
    expect(hot.getAttribute("fill")).toBe("rgb(52,103,255)");
    expect(within(chart).getByRole("img", { name: "Sun 12 AM: $0" }).getAttribute("fill")).toBe("rgb(239,244,255)");
    expect(within(chart).getAllByRole("img")).toHaveLength(7 * 24);
  });
});

describe("CompetitorReports page-parity 26 (#7, #148, #172)", () => {
  it("prints the report time zone as its UTC offset, the zone's name on hover", async () => {
    relayWith([CREATOR], KIND_ROWS, { preferences: { tz: null, report_tz: "Europe/Ljubljana", week_start: "monday" } });
    renderCard();
    const label = await screen.findByText("UTC+02:00");
    expect(label).toHaveAttribute("title", "Europe/Ljubljana");
    expect(screen.queryByText("Europe/Ljubljana")).toBeNull();
  });

  it("shows a failed Creator performance block as Request failed with a Retry that reads again", async () => {
    let fail = true;
    relayWith([CREATOR]);
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => {
      if (fail && path.startsWith("/admin/stats/per-model")) throw new Error("boom");
      return base(path);
    });
    renderCard();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    const failed = await screen.findAllByText("Request failed");
    expect(failed).toHaveLength(4);
    expect(failed[0].parentElement!.querySelector('svg[data-empty-art="error"]')).not.toBeNull();
    const perModelReads = () => get.mock.calls.filter(([p]) => String(p).startsWith("/admin/stats/per-model")).length;
    const before = perModelReads();
    fail = false;
    fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[0]);
    await waitFor(() => expect(perModelReads()).toBeGreaterThan(before));
    await waitFor(() => expect(screen.queryByText("Request failed")).toBeNull());
  });

  it("shows No data under the illustration when the range has no Creator", async () => {
    relayWith([]);
    renderCard();
    const table = await screen.findByRole("table", { name: "Creator statistics" });
    const empty = await within(table).findByText("No data");
    expect(empty.parentElement!.querySelector('svg[data-empty-art="data"]')).not.toBeNull();
  });

  it("counts a pending (uncleared) sale in Total earnings, the reads never narrowed to cleared", async () => {
    const pendingTip = { kind: "tip", total_cents: 3000, count: 1, net_cents: 2400 };
    relayWith(
      [{ ...CREATOR, revenue_by_kind: { subscription: 15000, tip: 3000 }, pending_revenue_cents: 3000, total_revenue_cents: 18000 }],
      [KIND_ROWS[0], pendingTip],
    );
    renderCard();
    const summary = await screen.findByRole("heading", { name: "Earnings summary" });
    const card = summary.closest("section")!;
    await waitFor(() => expect(within(card).getByRole("group", { name: "Total earnings" })).toHaveTextContent("$144"));
    expect(within(card).getByRole("group", { name: "Tips" })).toHaveTextContent("$24");
    expect(revenueReads().filter((q) => q.has("status")).every((q) => q.get("status") === "reversed")).toBe(true);
  });

  it("attaches zero global pointerdown/keydown listeners while report popovers are closed, and skips rollUp recomputation on unrelated re-renders", async () => {
    relayWith([CREATOR]);
    const addSpy = vi.spyOn(document, "addEventListener");
    const rollSpy = vi.spyOn(reportsMath, "rollUp");
    try {
      const { rerender, client } = renderCard();
      await screen.findByRole("heading", { name: "Earnings summary" });
      await waitFor(() => expect(rollSpy).toHaveBeenCalled());
      const closedGlobal = addSpy.mock.calls.filter(([ev]) => ev === "pointerdown" || ev === "keydown");
      expect(closedGlobal).toHaveLength(0);

      rollSpy.mockClear();
      rerender(<QueryClientProvider client={client}><CompetitorReports /></QueryClientProvider>);
      expect(rollSpy).not.toHaveBeenCalled();

      await act(() => client.refetchQueries({ queryKey: ["competitor"] }));
      expect(rollSpy).not.toHaveBeenCalled();

      relayWith([CREATOR], [{ ...KIND_ROWS[0], total_cents: 99000 }]);
      await act(() => client.refetchQueries({ queryKey: ["competitor"] }));
      await waitFor(() => expect(rollSpy).toHaveBeenCalled());

      addSpy.mockClear();
      fireEvent.click(screen.getByRole("button", { name: "Date range" }));
      expect(addSpy.mock.calls.filter(([ev]) => ev === "pointerdown" || ev === "keydown").length).toBeGreaterThanOrEqual(2);
    } finally {
      addSpy.mockRestore();
      rollSpy.mockRestore();
    }
  });

  it("keeps the tab/filter toolbar sticky, gives CreatorPerformance sidebar independent scroll, sorts CreatorTable columns with aria-sort, and flips DateRangePill at viewport edge", async () => {
    const creatorB = {
      ...CREATOR,
      account_id: "acc-b",
      display_name: "Creator B",
      total_revenue_cents: 50000,
      total_net_revenue_cents: 40000,
      revenue_by_kind: { subscription: 50000, tip: 0 },
      net_revenue_by_kind: { subscription: 40000, tip: 0 },
    };
    relayWith([CREATOR, creatorB]);
    renderCard();
    const table = await screen.findByRole("table", { name: "Creator statistics" });
    await within(table).findByRole("cell", { name: "Creator B" });

    const tablist = screen.getByRole("tablist", { name: "Creator reports" });
    expect(tablist.parentElement!.className).toContain("sticky");
    expect(tablist.parentElement!.className).toContain("top-[var(--chrome-top,0px)]");

    const creatorHeader = within(table).getByRole("columnheader", { name: "Creator" });
    expect(creatorHeader).toHaveAttribute("aria-sort", "none");
    const totalHeader = within(table).getByRole("columnheader", { name: "Total earnings" });
    expect(totalHeader).toHaveAttribute("aria-sort", "none");

    fireEvent.click(totalHeader);
    expect(totalHeader).toHaveAttribute("aria-sort", "descending");
    expect(totalHeader.textContent).toContain("↓");
    const bodyRowsDesc = within(within(table).getAllByRole("rowgroup")[1]).getAllByRole("row");
    expect(within(bodyRowsDesc[0]).getAllByRole("cell")[0]).toHaveTextContent("Creator B");

    fireEvent.click(totalHeader);
    expect(totalHeader).toHaveAttribute("aria-sort", "ascending");
    expect(totalHeader.textContent).toContain("↑");
    const bodyRowsAsc = within(within(table).getAllByRole("rowgroup")[1]).getAllByRole("row");
    expect(within(bodyRowsAsc[0]).getAllByRole("cell")[0]).toHaveTextContent("Creator A");

    fireEvent.click(creatorHeader);
    expect(creatorHeader).toHaveAttribute("aria-sort", "ascending");
    fireEvent.click(creatorHeader);
    expect(creatorHeader).toHaveAttribute("aria-sort", "descending");
    expect(within(within(table).getAllByRole("rowgroup")[1]).getAllByRole("row")[0]).toHaveTextContent("Creator B");

    const dateBtn = screen.getByRole("button", { name: "Date range" });
    const dateWrap = dateBtn.parentElement!;
    vi.spyOn(dateWrap, "getBoundingClientRect").mockReturnValue({
      left: window.innerWidth - 100, right: window.innerWidth - 10, top: 0, bottom: 32, width: 90, height: 32,
      x: window.innerWidth - 100, y: 0, toJSON: () => {},
    });
    fireEvent.click(dateBtn);
    const presetsGroup = screen.getByRole("group", { name: "Date presets" });
    const popover = presetsGroup.parentElement!.parentElement as HTMLElement;
    expect(popover.style.right).toBe("0px");

    fireEvent.click(screen.getByRole("tab", { name: "Creator performance" }));
    const creatorsList = await screen.findByRole("list", { name: "Creators" });
    expect(creatorsList.closest("aside")!.className).toContain("md:max-h-[calc(100dvh-var(--chrome-top,0px)-var(--report-toolbar-h,52px)-16px)]");
    expect(creatorsList.closest("aside")!.className).toContain("md:overflow-y-auto");
  });
});
