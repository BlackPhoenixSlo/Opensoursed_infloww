import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useUser: () => ({ user: { user_id: "owner-1", username: "owner" }, loading: false }),
  useOptionalUser: () => null,
}));
vi.mock("@/contexts/ChatterContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ChatterContext")>()),
  useChatter: () => ({ chatter: null }),
  useOptionalChatter: () => ({ chatter: null }),
}));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));
vi.mock("@/components/shell/useGrantedPages", async (orig) => ({
  ...(await orig<typeof import("@/components/shell/useGrantedPages")>()),
  useGrantedPages: () => null,
}));

import { FanslyCreator } from "@/components/fansly-manager/FanslyCreator";
import { FanslyEarnings } from "@/components/fansly-manager/FanslyEarnings";
import CompetitorReports from "@/components/home/CompetitorReports";
import { type ColCtx, creatorDayRows, creatorRows, statCol } from "@/components/home/reportsMath";
import PerModelKpiGrid from "@/components/stats/PerModelKpiGrid";
import type { PerModelRow, UncountedEntry } from "@/hooks/useStats";
import { resetScreenBundles } from "@/lib/screenBundle";
import { toLocalIso } from "@/lib/dateRange";
import { uncountedIn } from "@/lib/uncounted";
import { jsonRes, renderWithProviders } from "@/test-utils";

import { UncountedSales } from "./UncountedSales";

const read = (events: number, as_of = "2026-10-16T11:55:00.123456Z"): UncountedEntry =>
  ({ state: "read", as_of, events, reasons: events ? { unknown_amount: events } : {} });
const UNREAD: UncountedEntry = { state: "not_read_yet", as_of: null, events: null, reasons: {} };
const NONE = "Not counted yet";
const UNCHECKED = "Recent sales not checked yet";
const more = (n: number) => `${n} more recent sales seen, amount not known yet`;
const only = (n: number) => `${n} recent sales seen, amount not known yet`;
const ZERO = /\$0|—/;

const kinds = (tip: number) => ({ ppv: 0, post: 0, tip, subscription: 0, rebill: 0, custom: 0 });
const row = (id: string, cents: number, uncounted?: UncountedEntry, currency: string | null = "USD", net = cents) => ({
  account_id: id, display_name: id, currency, total_revenue_cents: cents, total_net_revenue_cents: net,
  revenue_by_kind: kinds(cents), pending_by_kind: kinds(0), net_revenue_by_kind: kinds(net), net_missing_count: net === cents ? 0 : 1,
  pending_revenue_cents: 0, pending_clears_by: null, messages_sent: 0, ppv_conversions: 0, new_subs_count: 2,
  active_subs_count: 0, ltv_cents: null, arpu_cents: null, spenders_count: 0,
  ...(uncounted && { uncounted }),
});

let models: ReturnType<typeof row>[];
let cents: number;
let entry: UncountedEntry | undefined;
let reportTz: string | null;
let soldAt: string;
const inRange = (e: UncountedEntry | undefined, u: URL): UncountedEntry | undefined => {
  const to = toLocalIso(u.searchParams.get("to"), true, reportTz ?? "UTC");
  return e?.state === "read" && to && Date.parse(soldAt) > Date.parse(to) ? { ...e, events: 0, reasons: {} } : e;
};
const sum = (of: (m: ReturnType<typeof row>) => number, from = models) => from.reduce((a, m) => a + of(m), 0);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-10-16T12:00:00Z"));
  window.history.replaceState(null, "", "/");
  models = [];
  cents = 0;
  entry = undefined;
  reportTz = "UTC";
  soldAt = "2026-10-16T11:00:00Z";
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const u = new URL(String(url), "http://localhost");
    if (u.pathname === "/admin/settings/applied") return jsonRes({ preferences: { tz: null, report_tz: reportTz, week_start: "monday" } });
    if (u.pathname === "/admin/stats/per-model") return jsonRes({ per_model: models.map((m) => (m.uncounted ? { ...m, uncounted: inRange(m.uncounted, u) } : m)) });
    if (u.pathname === "/admin/stats/revenue") {
      const byKind = u.searchParams.get("status") !== "reversed" && u.searchParams.get("group_by") === "kind";
      const fansly = u.searchParams.get("account_id") === "fy-1";
      const usd = models.filter((m) => m.currency === "USD");
      const gross = fansly ? cents : sum((m) => m.total_revenue_cents, usd);
      const net = fansly ? cents : sum((m) => m.total_net_revenue_cents, usd);
      const foreign = models.filter((m) => m.currency !== null && m.currency !== "USD");
      return jsonRes({ rows: byKind && gross > 0 ? [{ kind: "tip", total_cents: gross, count: 1, net_cents: net }] : [],
        ...(byKind && foreign.length > 0 && { currency: null,
          subtotals: foreign.map((m) => ({ currency: m.currency, cents: m.total_revenue_cents, net_cents: m.total_net_revenue_cents })) }),
        ...(entry && { uncounted: { "fy-1": inRange(entry, u) } }) });
    }
    if (u.pathname === "/admin/accounts") return jsonRes({ accounts: [], active_account_id: null });
    if (u.pathname === "/api/of/v2/subscribers") return jsonRes({ list: [], hasMore: false });
    return jsonRes({ detail: "unmocked" }, 404);
  }));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  resetScreenBundles();
});

describe("UncountedSales", () => {
  const show = (entries: (UncountedEntry | undefined)[], total: number, brief = false) => render(
    <UncountedSales entries={entries} cents={total} brief={brief}>TOTAL</UncountedSales>).container;

  it.each([
    ["no entry", [undefined], 0, "TOTAL"],
    ["read, nothing missed", [read(0)], 0, "TOTAL"],
    ["one sale beside a total", [read(1)], 500, "TOTAL1 more recent sale seen, amount not known yet"],
    ["sales beside a total", [read(3)], 500, `TOTAL${more(3)}`],
    ["sales and nothing counted", [read(3)], 0, `${NONE}${only(3)}`],
    ["not read, nothing counted", [UNREAD], 0, `${NONE}${UNCHECKED}`],
    ["not read beside a total", [UNREAD], 500, "TOTAL"],
    ["several Creators add their counts", [read(3), undefined, read(2), UNREAD], 500, `TOTAL${more(5)}`],
  ] as const)("%s", (_name, entries, total, text) => {
    expect(show([...entries], total).textContent).toBe(text);
  });

  const odd = (over: Partial<UncountedEntry>): UncountedEntry => ({ ...read(0), ...over });
  const gift = { type: "gift_card", events: 1, cents: 500 };
  const HIGH = "changed or gone on the site, earnings may be too high by up to";
  it.each([
    ["one receipt with an amount", [odd({ events: 1, receipts: [gift] })], 500, "1 more receipt not counted: gift_card $5.00", "+1 not counted"],
    ["a refund and an unreadable one", [odd({ events: 2, receipts: [{ type: "refund", events: 1, cents: -500 }, { type: "other", events: 1, cents: null }] })],
      500, "2 more receipts not counted: refund -$5.00, other (amount not known)", "+2 not counted"],
    ["one type on two Creators and a Fansly sale", [odd({ events: 1, receipts: [gift] }), odd({ events: 1, receipts: [gift] }), read(1)],
      500, "1 more recent sale seen, amount not known yet; 2 more receipts not counted: 2 gift_card $10.00", "+3 not counted"],
    ["a sale and a refund of one type on two Creators", [odd({ events: 1, receipts: [gift] }), odd({ events: 1, receipts: [{ ...gift, cents: -500 }] })],
      500, "2 more receipts not counted: gift_card $5.00, gift_card -$5.00", "+2 not counted"],
    ["a counted sale that vanished", [odd({ booked_off: { events: 1, high_cents: 550, low_cents: 0 } })], 500, `1 counted sale ${HIGH} $5.50`, "may be too high"],
    ["a counted sale that grew", [odd({ booked_off: { events: 1, high_cents: 0, low_cents: 100 } })],
      500, "1 counted sale changed or gone on the site, earnings may be too low by up to $1.00", "may be too low"],
    ["a counted sale whose date or fan changed", [odd({ booked_off: { events: 1, high_cents: 0, low_cents: 0 } })],
      500, "1 counted sale changed on the site, total unaffected", "changed, total unaffected"],
    ["everything at once", [odd({ events: 1, receipts: [gift], booked_off: { events: 1, high_cents: 100, low_cents: 0 } }),
      odd({ booked_off: { events: 1, high_cents: 50, low_cents: 200 } })], 500,
      `1 more receipt not counted: gift_card $5.00; 2 counted sales ${HIGH} $1.50 or too low by up to $2.00`, "+1 not counted, may be too high, may be too low"],
  ] as const)("LoyalFans: %s", (_name, entries, total, line, mark) => {
    expect(show([...entries], total).textContent).toBe(`TOTAL${line}`);
    cleanup();
    const brief = show([...entries], total, true);
    expect(brief.textContent).toBe(`TOTAL${mark}`);
    expect(brief.querySelector("[data-uncounted]")?.getAttribute("title")).toBe(line);
  });

  const SOME = "Some sales not checked yet";
  it.each([
    ["before the first read", { ...UNREAD, unchecked: true }, 94900, `TOTAL${SOME}`, "TOTALnot checked yet"],
    ["an old part not read", odd({ unchecked: true }), 94900, `TOTAL${SOME}`, "TOTALnot checked yet"],
    ["nothing counted", odd({ unchecked: true }), 0, `${NONE}${SOME}`, NONE],
    ["beside another sign", odd({ events: 1, receipts: [gift], unchecked: true }), 500,
      "TOTAL1 more receipt not counted: gift_card $5.00; some sales not checked yet", "TOTAL+1 not counted, not checked yet"],
  ] as const)("LoyalFans not all read, %s", (_name, e, total, full, brief) => {
    expect(show([e as UncountedEntry, read(0)], total).textContent).toBe(full);
    cleanup();
    expect(show([e as UncountedEntry], total, true).textContent).toBe(brief);
  });

  it("adds no markup when there is nothing to say", () => {
    expect(show([read(0)], 0).innerHTML).toBe("TOTAL");
  });

  it("brief replaces a zero total and marks a partial one without the line", () => {
    expect(show([read(3)], 0, true).textContent).toBe(NONE);
    cleanup();
    expect(show([read(3)], 500, true).textContent).toBe("TOTAL+3 not counted");
    cleanup();
    expect(show([read(0)], 500, true).innerHTML).toBe("TOTAL");
    cleanup();
    expect(show([UNREAD], 500, true).innerHTML).toBe("TOTAL");
  });

  it("the line and the replaced total wrap instead of widening their box", () => {
    const { children } = show([read(3)], 0);
    expect([...children].map((c) => c.className)).toEqual([expect.stringContaining("whitespace-normal"), expect.stringContaining("whitespace-normal")]);
  });
});

describe("uncountedIn", () => {
  const now = "2026-10-16T23:59:59.999Z";
  const yesterday = "2026-10-15T23:59:59.999Z";
  it.each([
    ["includes today", read(3), now, true],
    ["is open", read(3), null, true],
    ["ended yesterday: the relay already scoped it", read(3), yesterday, true],
    ["ended yesterday, not read", UNREAD, yesterday, false],
    ["includes today, not read", UNREAD, now, true],
    ["ended yesterday, LoyalFans not all read", { ...UNREAD, unchecked: true } as UncountedEntry, yesterday, true],
  ] as const)("a range that %s", (_name, e, to, kept) => {
    expect(uncountedIn(e, to)).toEqual(kept ? e : undefined);
  });
});

describe("Fansly Earnings", () => {
  const open = async () => {
    renderWithProviders(<FanslyEarnings accountId="fy-1" />);
    return screen.findByTestId("fansly-earnings-total");
  };

  it("keeps the total and adds the recent sales it could not count", async () => {
    [cents, entry] = [2500, read(3)];
    expect((await open()).textContent).toBe(`$25${more(3)}`);
  });

  it("nothing counted: no zero, and nothing on the page claims there were no purchases", async () => {
    entry = read(3);
    expect((await open()).textContent).toBe(`${NONE}${only(3)}`);
    expect(screen.queryByText("No purchases in this range")).toBeNull();
    expect(screen.queryByText("0 purchases")).toBeNull();
  });

  it("a range that ended yesterday is as before", async () => {
    entry = read(3);
    await open();
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "2026-10-15" } });
    await waitFor(() => expect(screen.getByTestId("fansly-earnings-total").textContent).toBe("$0"));
    expect(screen.getByText("No purchases in this range")).toBeInTheDocument();
    expect(screen.getByText("0 purchases")).toBeInTheDocument();
  });

  it("dates are days in the agency's report zone: its yesterday is over even while the browser's today runs", async () => {
    [entry, reportTz] = [read(3), "Pacific/Kiritimati"];
    expect((await open()).textContent).toBe(`${NONE}${only(3)}`);
    expect(screen.getByLabelText("End date")).toHaveValue("2026-10-17");
    fireEvent.change(screen.getByLabelText("End date"), { target: { value: "2026-10-16" } });
    await waitFor(() => expect(screen.getByTestId("fansly-earnings-total").textContent).toBe("$0"));
  });
});

describe("Fansly Creator", () => {
  it.each([
    [2500, read(3), `$25${more(3)}`, true],
    [0, read(3), `${NONE}${only(3)}`, false],
    [0, UNREAD, `${NONE}${UNCHECKED}`, false],
    [0, read(0), "$0", true],
  ])("%i cents counted", async (total, e, text, purchases) => {
    [cents, entry] = [total, e];
    renderWithProviders(<FanslyCreator accountId="fy-1" />);
    expect((await screen.findByTestId("fansly-creator-revenue")).textContent).toBe(text);
    expect(screen.queryByText(/^\d+ purchases?$/) !== null).toBe(purchases);
  });
});

describe("export", () => {
  const cols = [statCol("totalEarnings"), statCol("newSubscribersLtv"), statCol("newSubscribers")];
  const ctx: ColCtx = { hours: 24, agencyCents: 0, net: false, endsNow: true };
  it.each([
    ["nothing counted: total and averages stay empty", row("A", 0, read(3)), false, ["", "", 2]],
    ["not read yet: the same", row("A", 0, UNREAD), false, ["", "", 2]],
    ["counted", row("A", 500, read(3)), false, [5, 2.5, 2]],
    ["no entry: the zero stays", row("A", 0), false, [0, 0, 2]],
    ["net not known: empty in the net view", row("A", 500, read(3), "USD", 0), true, ["", "", 2]],
    ["net not known, gross view", row("A", 500, read(3), "USD", 0), false, [5, 2.5, 2]],
  ] as const)("%s", (_name, m, net, want) => {
    expect(creatorRows(cols, [m as unknown as PerModelRow], { ...ctx, net })[1]).toEqual(["A", ...want]);
  });

  it.each([
    ["nothing counted: every earnings cell is empty", row("A", 0, read(3)), false, 0, ""],
    ["not read yet: the same", row("A", 0, UNREAD), false, 0, ""],
    ["net not known: empty in the net view", row("A", 500, read(3), "USD", 0), true, 500, ""],
    ["net not known, gross view", row("A", 500, read(3), "USD", 0), false, 500, 5],
    ["no entry: the zero stays", row("A", 0), false, 0, 0],
  ] as const)("by day, %s", async (_name, m, net, cents, want) => {
    const day = "2026-10-16";
    const revenue = (rows: unknown[]) => ({ currency: "USD", rows }) as never;
    const earned = revenue([{ day, total_cents: cents, net_cents: 0, by_kind: [{ kind: "tip", total_cents: cents, net_cents: 0 }] }]);
    const [, out] = await creatorDayRows([m as unknown as PerModelRow], [day], net, async () => ({ earned, reversed: revenue([]) }));
    const other = want === "" ? "" : 0;
    expect(out).toEqual(["A", day, want, other, want, other, other, other, 0]);
  });
});

describe("Creator reports", () => {
  const open = () => renderWithProviders(<CompetitorReports />);
  const totalCell = async (name: string, title = "Total earnings") => {
    const cell = await screen.findByRole("cell", { name });
    const at = screen.getAllByRole("columnheader").findIndex((h) => h.textContent?.startsWith(title));
    return within(cell.closest("tr")!).getAllByRole("cell")[at];
  };
  const statCard = () => within(screen.getByRole("list", { name: "Creator statistics cards" })).getByRole("group", { name: "Total earnings" });
  const tile = () => screen.getAllByRole("group", { name: "Total earnings" })[0];
  const earnings = () => screen.getByRole("heading", { name: "Earnings", level: 3 }).closest("section")!;
  const pastMonth = () => {
    fireEvent.click(screen.getByRole("button", { name: "Date range" }));
    fireEvent.click(within(screen.getByRole("group", { name: "Date presets" })).getByRole("button", { name: "September" }));
  };

  it("table rows: a total keeps its line, a zero total and its averages are not shown as fact", async () => {
    models = [row("Counted", 25000, read(3)), row("Reais", 0, read(4), null), row("Zero", 0, read(2)),
      row("Unread", 0, UNREAD), row("Plain", 0)];
    open();
    expect((await totalCell("Counted")).textContent).toBe(`$250${more(3)}`);
    expect((await totalCell("Reais")).textContent).toBe(`${NONE}${only(4)}`);
    expect((await totalCell("Zero")).textContent).toBe(`${NONE}${only(2)}`);
    expect((await totalCell("Unread")).textContent).toBe(`${NONE}${UNCHECKED}`);
    expect((await totalCell("Plain")).innerHTML).toBe("$0");
    expect((await totalCell("Zero", "New subscriber LTV")).textContent).toBe("-");
    expect((await totalCell("Plain", "New subscriber LTV")).textContent).toBe("$0");
  });

  it("the sum over Creators adds the counts, never an amount", async () => {
    models = [row("Counted", 25000, read(3)), row("Reais", 0, read(4), null)];
    open();
    await totalCell("Counted");
    expect(statCard().textContent).toContain(`$250${more(7)}`);
    await waitFor(() => expect(tile().textContent).toContain("$250"));
    expect(tile().textContent).not.toContain("recent");
  });

  it("only uncounted sales: no earnings total on the overview reads zero", async () => {
    models = [row("Zero", 0, read(4))];
    open();
    await totalCell("Zero");
    expect(statCard().textContent).toContain(`${NONE}${only(4)}`);
    await waitFor(() => expect(tile().textContent).toContain(NONE));
    for (const el of [statCard(), tile(), screen.getByRole("group", { name: "Gross earnings" }), screen.getByRole("group", { name: "Net earnings" })]) {
      expect(el.textContent).toContain(NONE);
      expect(el.textContent).not.toMatch(ZERO);
    }
  });

  it("sales counted without a net figure are never a zero in the net view, and stay in gross", async () => {
    models = [row("Fees", 25000, read(3), "USD", 0)];
    open();
    expect((await totalCell("Fees")).textContent).toBe(`${NONE}${only(3)}`);
    expect((await totalCell("Fees", "New subscriber LTV")).textContent).toBe("-");
    expect(statCard().textContent).toContain(`${NONE}${only(3)}`);
    await waitFor(() => expect(screen.getByRole("group", { name: "Gross earnings" }).textContent).toContain("$250"));
    for (const el of [statCard(), tile(), screen.getByRole("group", { name: "Net earnings" })]) {
      expect(el.textContent).toContain(NONE);
      expect(el.textContent).not.toMatch(ZERO);
    }
    fireEvent.click(screen.getByRole("tab", { name: "Creator performance" }));
    const legend = await screen.findByRole("list", { name: "Earnings breakdown legend" });
    await waitFor(() => expect(earnings().textContent).toContain(`${NONE}${only(3)}`));
    expect(within(legend).getByText("Tips").parentElement!.textContent).toBe("Tips--");
  });

  it("an amount counted in another currency is not called uncounted", async () => {
    models = [row("Reais", 25000, undefined, "BRL"), row("Zero", 0, read(4))];
    open();
    expect((await totalCell("Zero")).textContent).toBe(`${NONE}${only(4)}`);
    await waitFor(() => expect(tile().textContent).toMatch(/R\$\s?250/));
    expect(statCard().textContent).toMatch(/R\$\s?250/);
    expect(statCard().textContent).toContain(more(4));
    expect(tile().textContent + statCard().textContent!).not.toContain(NONE);
  });

  it("a range that ended before today is as before", async () => {
    models = [row("Zero", 0, read(4)), row("Unread", 0, UNREAD)];
    open();
    await totalCell("Zero");
    pastMonth();
    await waitFor(async () => expect((await totalCell("Zero")).innerHTML).toBe("$0"));
    expect((await totalCell("Unread")).innerHTML).toBe("$0");
    expect(document.body.textContent).not.toMatch(/Not counted yet|recent sales/i);
  });

  it("the picked Creator says it, and Hide $0 creators keeps a Creator with only uncounted sales", async () => {
    models = [row("Counted", 25000, read(3)), row("Reais", 0, read(4), null), row("Unread", 0, UNREAD), row("Plain", 0)];
    open();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    const list = within(await screen.findByRole("list", { name: "Creators" }));
    await list.findByRole("button", { name: "Counted" });
    expect(list.getAllByRole("button").map((b) => b.textContent)).toEqual(["Counted", "Reais", "Unread"]);
    expect(screen.getByText("1 zero-revenue creator hidden")).toBeInTheDocument();
    await waitFor(() => expect(earnings().textContent).toContain(more(3)));
    expect(earnings().textContent).not.toContain(NONE);

    fireEvent.click(list.getByRole("button", { name: "Reais" }));
    await waitFor(() => expect(earnings().textContent).toContain(only(4)));
    expect(earnings().textContent).toContain(NONE);
    const legend = screen.getByRole("list", { name: "Earnings breakdown legend" });
    expect(within(legend).getByText("Tips").parentElement!.textContent).toBe("Tips--");
  });

  it("a Creator whose sales were not read yet is not said to have earned nothing", async () => {
    models = [row("Unread", 0, UNREAD)];
    open();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    expect(await screen.findByRole("button", { name: "Unread" })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/No creator earned|zero-revenue/);
  });

  it("the picked Creator keeps the counted total beside the line", async () => {
    models = [row("Counted", 25000, read(3))];
    open();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    await screen.findByRole("list", { name: "Earnings breakdown legend" });
    await waitFor(() => expect(earnings().textContent).toContain(`Total earnings $250${more(3)}`));
  });

  it("the picked Creator keeps the counted total beside a counted sale that changed", async () => {
    models = [row("Counted", 25000, { ...read(0), booked_off: { events: 1, high_cents: 550, low_cents: 0 } })];
    open();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    await screen.findByRole("list", { name: "Earnings breakdown legend" });
    await waitFor(() => expect(earnings().textContent).toContain(
      "Total earnings $2501 counted sale changed or gone on the site, earnings may be too high by up to $5.50"));
  });

  it("the picked Creator keeps the counted total beside sales not all checked", async () => {
    models = [row("Counted", 25000, { ...read(0), unchecked: true })];
    open();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    await screen.findByRole("list", { name: "Earnings breakdown legend" });
    await waitFor(() => expect(earnings().textContent).toContain("Total earnings $250Some sales not checked yet"));
  });

  it("the picked Creator gets no extra total when nothing was missed", async () => {
    models = [row("Plain", 25000, read(0))];
    open();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    const legend = await screen.findByRole("list", { name: "Earnings breakdown legend" });
    await waitFor(() => expect(within(legend).getByText("Tips").parentElement!.textContent).toContain("$250"));
    expect(earnings().textContent).not.toContain("Total earnings");
  });

  it("Hide $0 creators drops that Creator again on a past range", async () => {
    models = [row("Counted", 25000, read(3)), row("Reais", 0, read(4), null)];
    open();
    fireEvent.click(await screen.findByRole("tab", { name: "Creator performance" }));
    await screen.findByRole("button", { name: "Reais" });
    pastMonth();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Reais" })).toBeNull());
    expect(screen.getByRole("button", { name: "Counted" })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/recent sales/);
  });
});

describe("per-Creator cards", () => {
  const TODAY = "2026-10-16T23:59:59.999Z";
  const open = async (to: string) => {
    const { container } = renderWithProviders(<PerModelKpiGrid from="2026-09-17T00:00:00.000Z" to={to} />);
    await screen.findByText(`${models.length} model${models.length === 1 ? "" : "s"}`);
    return (id: string) => [...container.querySelectorAll<HTMLElement>("div.p-4")].find((c) => c.textContent?.includes(id))!;
  };

  it("keeps a total with its line, and shows no zero where nothing was counted", async () => {
    models = [row("Counted", 25000, read(3)), row("Zero", 0, read(4)), row("Unread", 0, UNREAD)];
    const card = await open(TODAY);
    expect(card("Counted").textContent).toContain(`$250${more(3)}`);
    expect(card("Zero").textContent).toContain(`${NONE}${only(4)}`);
    expect(card("Unread").textContent).toContain(`${NONE}${UNCHECKED}`);
    for (const id of ["Zero", "Unread"]) expect(card(id).textContent).not.toContain("$0");
  });

  it("a past range keeps the sales the relay saw inside it", async () => {
    soldAt = "2026-10-15T10:00:00Z";
    models = [row("Zero", 0, read(4))];
    const card = await open("2026-10-15T23:59:59.999Z");
    expect(card("Zero").textContent).toContain(`${NONE}${only(4)}`);
  });

  it("a range that ended yesterday is the card without an entry", async () => {
    const end = "2026-10-15T23:59:59.999Z";
    models = [row("Zero", 0, read(4))];
    const withEntry = (await open(end))("Zero").innerHTML;
    cleanup();
    models = [row("Zero", 0)];
    expect(withEntry).toBe((await open(end))("Zero").innerHTML);
    expect(withEntry).toContain("$0");
  });
});
