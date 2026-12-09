import { describe, expect, it } from "vitest";

import { FIXTURE_ACCOUNT_ID, fixtureFanvueReads } from "@/lib/fanvueFixtures";
import type { IngestHealthResp, PayoutStatsResp, RevenueResp } from "@/lib/fanvueReads";

import {
  buildEarningsListQuery, buildEarningsQuery, chartPoints, EARN_SOURCES, EARNINGS_LIST_INITIAL, earningRows, earningsInitial, earningsListView,
  earningsMore, earningsView, kindLabel, LIST_PAGE, selectEarnings, statementOf, syncPausedLine, type EarningRow, type EarningsListView, type EarningsView,
} from "./earningsView";
import type { ListAction } from "./fanvueListView";

const TODAY = "2026-11-30";
const START = earningsInitial(TODAY);

describe("earnings view and buildEarningsQuery", () => {
  it("opens on All for the last 30 days", () => {
    expect(START).toMatchObject({ filter: "all", range: { from: "2026-11-01", to: TODAY }, cursor: null });
  });

  it.each<[string, ListAction<EarningsView>[], ReturnType<typeof buildEarningsQuery>]>([
    ["initial", [], {
      revenue: { from: "2026-11-01", to: TODAY, group_by: "kind", include_net: true },
      payoutStats: { startDate: "2026-11-01", endDate: TODAY },
      earningsChart: { start: "2026-11-01", end: TODAY },
    }],
    ["a source changes no read", [{ type: "setFilter", filter: "tips" }], {
      revenue: { from: "2026-11-01", to: TODAY, group_by: "kind", include_net: true },
      payoutStats: { startDate: "2026-11-01", endDate: TODAY },
      earningsChart: { start: "2026-11-01", end: TODAY },
    }],
    ["messages and a new range", [{ type: "setFilter", filter: "messages" }, { type: "setRange", range: { from: "2026-10-01", to: "2026-10-31" } }], {
      revenue: { from: "2026-10-01", to: "2026-10-31", group_by: "kind", include_net: true },
      payoutStats: { startDate: "2026-10-01", endDate: "2026-10-31" },
      earningsChart: { start: "2026-10-01", end: "2026-10-31" },
    }],
    ["a half range sends nothing", [{ type: "setRange", range: { from: "2026-10-01", to: "" } }], null],
    ["a reversed range sends nothing", [{ type: "setRange", range: { from: "2026-11-02", to: "2026-11-01" } }], null],
    ["over a year sends nothing", [{ type: "setRange", range: { from: "2024-11-01", to: TODAY } }], null],
    ["a cleared range sends nothing", [{ type: "setRange", range: null }], null],
  ])("%s", (_n, actions, want) => {
    expect(buildEarningsQuery(actions.reduce(earningsView, START))).toEqual(want);
  });

  it("chartPoints reads the selected source's series under the Relay's keys", () => {
    const series = (date: string) => ({ chartAmount: [{ date, count: 1 }], chartCount: [], total: 1, gross: 1, delta: 0 });
    const d = { total: series("all"), subscribes: series("subs"), tips: series("tips"), chat_messages: series("msgs"), messages: series("stale"), post: series("post") };
    expect(EARN_SOURCES.map((s) => chartPoints(d, s.value)[0]?.date)).toEqual(["all", "subs", "tips", "msgs", "post"]);
    expect(chartPoints({ total: series("all") }, "posts")).toEqual([]);
    expect(chartPoints(undefined, "all")).toEqual([]);
  });

  it("statementOf picks the source's totals in cents and lists months newest first", () => {
    const d: PayoutStatsResp = {
      list: {
        months: { 1790812800: { total_gross: 124.9, total_net: 99.92 }, 1793491200: { total_gross: 259.88, total_net: 207.9 } },
        total: { all: { total_gross: 384.78, total_net: 307.82 }, chat_messages: { total_gross: 95, total_net: 76 }, post: { total_gross: 30, total_net: 24 } },
      },
    };
    expect(statementOf(d, "all")).toEqual({
      gross: 38478, net: 30782,
      months: [{ month: "2026-11", gross: 25988, net: 20790 }, { month: "2026-10", gross: 12490, net: 9992 }],
    });
    expect(statementOf(d, "messages")).toMatchObject({ gross: 9500, net: 7600 });
    expect(statementOf(d, "posts")).toMatchObject({ gross: 3000, net: 2400 });
    expect(statementOf(d, "tips")).toMatchObject({ gross: null, net: null });
  });
});

const L = EARNINGS_LIST_INITIAL;
const run = (actions: ListAction<EarningsListView>[]) => actions.reduce(earningsListView, L);

describe("earnings list view and buildEarningsListQuery", () => {
  it.each<[string, ListAction<EarningsListView>[], ReturnType<typeof buildEarningsListQuery>]>([
    ["30 days by day with kinds", [], { from: "2026-11-01", to: TODAY, group_by: "day", by_kind: true, include_net: true }],
    ["7 days", [{ type: "setTab", tab: "7d" }], { from: "2026-11-24", to: TODAY, group_by: "day", by_kind: true, include_net: true }],
    ["90 days", [{ type: "setTab", tab: "90d" }], { from: "2026-09-02", to: TODAY, group_by: "day", by_kind: true, include_net: true }],
    ["12 months", [{ type: "setTab", tab: "365d" }], { from: "2025-12-01", to: TODAY, group_by: "day", by_kind: true, include_net: true }],
    ["type and Load more never change the read", [{ type: "setFilter", filter: "tips" }, earningsMore(LIST_PAGE)],
      { from: "2026-11-01", to: TODAY, group_by: "day", by_kind: true, include_net: true }],
  ])("%s", (_n, actions, want) => {
    expect(buildEarningsListQuery(run(actions), TODAY)).toEqual(want);
  });

  it("timeframe and type reset Load more; more grows by a page", () => {
    expect(run([earningsMore(LIST_PAGE)]).cursor).toBe(2 * LIST_PAGE);
    expect(run([earningsMore(LIST_PAGE), { type: "setFilter", filter: "tips" }]).cursor).toBeNull();
    expect(run([earningsMore(LIST_PAGE), { type: "setTab", tab: "7d" }]).cursor).toBeNull();
  });
});

describe("earningRows, kindLabel and selectEarnings", () => {
  it("flattens the relay's day rows into one row per day and kind; a missing net is unknown", () => {
    const d: RevenueResp = {
      rows: [
        { day: "2026-11-02", kind: null, total_cents: 900, count: 3, by_kind: [
          { kind: "tip", total_cents: 500, count: 1, net_cents: 400, net_missing_count: 0 },
          { kind: "subscription", total_cents: 300, count: 1, net_cents: 0, net_missing_count: 1 },
          { kind: "ppv_post", total_cents: 100, count: 1 },
        ] },
        { day: "2026-11-03", kind: null, total_cents: 0, count: 0, by_kind: [] },
        { day: "2026-11-04", kind: null, total_cents: 50, count: 1 },
      ],
    };
    expect(earningRows(d)).toEqual([
      { day: "2026-11-02", kind: "tip", total_cents: 500, count: 1, net_cents: 400 },
      { day: "2026-11-02", kind: "subscription", total_cents: 300, count: 1, net_cents: null },
      { day: "2026-11-02", kind: "ppv_post", total_cents: 100, count: 1, net_cents: null },
    ]);
  });

  it.each([["subscription", "Subscriptions"], ["rebill", "Subscriptions"], ["tip", "Tips"], ["ppv_message", "Messages"], ["custom", "Messages"],
    ["ppv_post", "Posts"], ["referral", "Other"], [null, "Other"]] as const)("%s reads %s", (kind, want) => {
    expect(kindLabel(kind)).toBe(want);
  });

  const rows: EarningRow[] = [
    { day: "2026-11-01", kind: "tip", total_cents: 100, count: 1, net_cents: null },
    { day: "2026-11-03", kind: "subscription", total_cents: 300, count: 1, net_cents: null },
    { day: "2026-11-03", kind: "tip", total_cents: 900, count: 2, net_cents: null },
    { day: "2026-11-02", kind: "rebill", total_cents: 200, count: 1, net_cents: null },
  ];
  const ids = (v: EarningsListView) => selectEarnings(rows, v).shown.map((r) => `${r.day} ${r.kind}`);

  it.each<[string, Partial<EarningsListView>, string[]]>([
    ["all, newest day first, bigger first within a day", {}, ["2026-11-03 tip", "2026-11-03 subscription", "2026-11-02 rebill", "2026-11-01 tip"]],
    ["tips", { filter: "tips" }, ["2026-11-03 tip", "2026-11-01 tip"]],
    ["subscriptions take rebills", { filter: "subscriptions" }, ["2026-11-03 subscription", "2026-11-02 rebill"]],
    ["posts", { filter: "posts" }, []],
    ["a cursor shows that many", { cursor: 2 }, ["2026-11-03 tip", "2026-11-03 subscription"]],
  ])("%s", (_n, patch, want) => {
    expect(ids({ ...L, ...patch })).toEqual(want);
  });

  it("shows a page at first and counts every match", () => {
    const many: EarningRow[] = Array.from({ length: LIST_PAGE + 5 }, (_, i) => ({ day: `2026-10-${String(i + 1).padStart(2, "0")}`, kind: "tip", total_cents: i, count: 1, net_cents: null }));
    expect(selectEarnings(many, L)).toMatchObject({ total: LIST_PAGE + 5 });
    expect(selectEarnings(many, L).shown).toHaveLength(LIST_PAGE);
    expect(selectEarnings(many, run([earningsMore(LIST_PAGE)])).shown).toHaveLength(LIST_PAGE + 5);
  });
});

describe("the revenue fixture answers in the relay's shape for each group_by", () => {
  const sum = (d: RevenueResp) => d.rows.reduce((n, r) => n + r.total_cents, 0);
  const W = { from: "2026-11-01", to: TODAY };

  it("by kind: one row per kind, day null, no nesting", async () => {
    const d = await fixtureFanvueReads().revenue({ ...W, group_by: "kind", include_net: true });
    expect(d.rows.map((r) => [r.day, r.kind, r.by_kind])).toEqual(
      ["subscription", "ppv_message", "rebill", "tip", "ppv_post"].map((k) => [null, k, undefined]));
    expect(sum(d)).toBe(31982);
    expect(d.rows.find((r) => r.kind === "ppv_post")).toMatchObject({ net_missing_count: 1 });
  });

  it("by day: kind null, kinds nested only with by_kind", async () => {
    const days = await fixtureFanvueReads().revenue({ ...W, group_by: "day", by_kind: true });
    expect(days.rows.every((r) => r.day && r.kind === null && Array.isArray(r.by_kind))).toBe(true);
    expect(sum(days)).toBe(31982);
    const plain = await fixtureFanvueReads().revenue({ ...W, group_by: "day" });
    expect(plain.rows.every((r) => r.by_kind === undefined)).toBe(true);
  });

  it("without include_net no net, fee or VAT comes back, nested kinds included", async () => {
    const NET = ["net_cents", "net_missing_count", "fee_cents", "vat_cents"];
    const hasNet = (r: object) => NET.some((k) => k in r);
    const reads = fixtureFanvueReads();
    for (const p of [{ group_by: "kind" }, { group_by: "day", by_kind: true }] as const) {
      const gross = await reads.revenue({ ...W, ...p });
      expect(gross.rows.flatMap((r) => [r, ...(r.by_kind ?? [])]).some(hasNet)).toBe(false);
      const net = await reads.revenue({ ...W, ...p, include_net: true });
      expect(net.rows.every((r) => hasNet(r) && (r.by_kind ?? []).every(hasNet))).toBe(true);
    }
  });
});

describe("the chart and payout fixtures answer in the Relay's pinned shape", () => {
  it("earnings chart: every series in one reply under OnlyFans keys, each with points, counts and sums", async () => {
    const d = await fixtureFanvueReads().earningsChart({ start: "2026-11-01", end: TODAY });
    expect(Object.keys(d).sort()).toEqual(EARN_SOURCES.map((s) => s.series).sort());
    for (const s of Object.values(d)) expect(Object.keys(s ?? {}).sort()).toEqual(["chartAmount", "chartCount", "delta", "gross", "total"]);
    const parts = EARN_SOURCES.filter((s) => s.series !== "total").reduce((n, s) => n + (d[s.series]?.total ?? 0), 0);
    expect(parts).toBe(d.total?.total);
  });

  it("payout stats: totals under OnlyFans keys, months keyed by month-start epoch seconds", async () => {
    const d = await fixtureFanvueReads().payoutStats({ startDate: "2026-11-01", endDate: TODAY });
    expect(Object.keys(d.list.total ?? {}).sort()).toEqual(EARN_SOURCES.map((s) => s.stats).sort());
    for (const ts of Object.keys(d.list.months ?? {})) expect(new Date(Number(ts) * 1000).toISOString()).toMatch(/-01T00:00:00\.000Z$/);
  });
});

describe("syncPausedLine reads the ingest health row for this Creator", () => {
  const NOW = Date.parse("2026-12-05T17:31:56Z");
  const health = async (row: Partial<IngestHealthResp["accounts"][number]>, id = FIXTURE_ACCOUNT_ID): Promise<IngestHealthResp> => {
    const h = await fixtureFanvueReads().ingestHealth();
    return { ...h, accounts: h.accounts.map((a) => ({ ...a, ...row, account_id: id })) };
  };

  it.each([
    ["healthy", {}, null],
    ["paused, naive UTC until", { current_status: "paused", paused_until: "2026-12-05T18:01:54.043064" }, "Fanvue sales sync is paused. Retrying in 30 min."],
    ["paused, Z until", { current_status: "paused", paused_until: "2026-12-05T17:33:00Z" }, "Fanvue sales sync is paused. Retrying in 2 min."],
    ["paused, until passed", { current_status: "paused", paused_until: "2026-12-05T17:00:00" }, "Fanvue sales sync is paused. Retrying soon."],
    ["paused, no until", { current_status: "paused", paused_until: null }, "Fanvue sales sync is paused. Retrying soon."],
  ] as const)("%s", async (_, row, want) => {
    expect(syncPausedLine(await health(row), FIXTURE_ACCOUNT_ID, NOW)).toBe(want);
  });

  it("another Creator's pause, no data or no Creator says nothing", async () => {
    const other = await health({ current_status: "paused", paused_until: "2026-12-05T18:01:54" }, "someone-else");
    expect(syncPausedLine(other, FIXTURE_ACCOUNT_ID, NOW)).toBeNull();
    expect(syncPausedLine(undefined, FIXTURE_ACCOUNT_ID, NOW)).toBeNull();
    expect(syncPausedLine(other, null, NOW)).toBeNull();
  });
});
