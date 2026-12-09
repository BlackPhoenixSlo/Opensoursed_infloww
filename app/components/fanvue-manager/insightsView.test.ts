import { describe, expect, it } from "vitest";

import { buildEarningsQuery, earningsInitial } from "./earningsView";
import { defaultRange } from "./fanvueDays";
import {
  ARGS, fromSearch, insightsView, kindTiles, nextCursor, refundKind, retentionTiles, toSearch, usesRange, type Action, type InsightsState,
} from "./insightsView";

const TODAY = "2026-11-30";
const START: InsightsState = { tab: "earnings", from: "2026-11-01", to: "2026-11-30" };
const run = (actions: Action[], from: InsightsState = START) => actions.reduce(insightsView, from);

describe("insightsView reducer", () => {
  it.each<[string, Action[], InsightsState]>([
    ["tab switches the tab, keeps the range", [{ type: "tab", tab: "subscribers" }], { ...START, tab: "subscribers" }],
    ["range sets both ends, keeps the tab", [{ type: "tab", tab: "top" }, { type: "range", from: "2026-10-01", to: "2026-10-15" }],
      { tab: "top", from: "2026-10-01", to: "2026-10-15" }],
    ["a one-day range is fine", [{ type: "range", from: "2026-11-05", to: "2026-11-05" }], { ...START, from: "2026-11-05", to: "2026-11-05" }],
    ["a cleared end is ignored", [{ type: "range", from: "2026-11-05", to: "" }], START],
    ["an inverted range is ignored", [{ type: "range", from: "2026-11-20", to: "2026-11-10" }], START],
    ["a non-date is ignored", [{ type: "range", from: "2026-02-30", to: "2026-03-01" }], START],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toEqual(want);
  });

  it.each<[string, Action]>([
    ["same tab", { type: "tab", tab: "earnings" }],
    ["same range", { type: "range", from: START.from, to: START.to }],
    ["ignored range", { type: "range", from: "", to: "" }],
  ])("a no-op keeps the same state object: %s", (_name, action) => {
    expect(insightsView(START, action)).toBe(START);
  });
});

describe("fromSearch", () => {
  it.each<[string, string, InsightsState]>([
    ["empty", "", { tab: "earnings", ...defaultRange(TODAY) }],
    ["unknown tab", "tab=aiChatbot", { tab: "earnings", ...defaultRange(TODAY) }],
    ["tab only", "tab=subscribers", { tab: "subscribers", from: "2026-11-01", to: "2026-11-30" }],
    ["one end only", "tab=top&from=2026-10-01", { tab: "top", from: "2026-11-01", to: "2026-11-30" }],
    ["inverted range", "from=2026-10-10&to=2026-10-01", { tab: "earnings", from: "2026-11-01", to: "2026-11-30" }],
    ["bad date", "from=2026-13-01&to=2026-13-02", { tab: "earnings", from: "2026-11-01", to: "2026-11-30" }],
    ["full", "tab=top&from=2026-10-01&to=2026-10-31", { tab: "top", from: "2026-10-01", to: "2026-10-31" }],
    ["retention tab", "tab=retention", { tab: "retention", from: "2026-11-01", to: "2026-11-30" }],
    ["refunds tab", "tab=refunds&from=2026-10-01&to=2026-10-31", { tab: "refunds", from: "2026-10-01", to: "2026-10-31" }],
  ])("%s", (_name, search, want) => {
    expect(fromSearch(search, TODAY)).toEqual(want);
  });

});

describe("URL round trip", () => {
  it.each<InsightsState>([
    START,
    { tab: "subscribers", from: "2026-01-01", to: "2026-06-30" },
    { tab: "top", from: "2025-12-31", to: "2025-12-31" },
  ])("fromSearch(toSearch(%o)) is the same view", (s) => {
    expect(fromSearch(toSearch(s), TODAY)).toEqual(s);
  });

  it("keeps the other params, such as ?creator=, and replaces the old view", () => {
    const q = new URLSearchParams(toSearch({ tab: "top", from: "2026-10-01", to: "2026-10-31" }, "creator=fv-b&tab=earnings&from=x"));
    expect(Object.fromEntries(q)).toEqual({ creator: "fv-b", tab: "top", from: "2026-10-01", to: "2026-10-31" });
  });
});

describe("ARGS", () => {
  it.each(Object.keys(ARGS) as (keyof typeof ARGS)[])("%s dates follow the range", (name) => {
    const args = ARGS[name]({ tab: "earnings", from: "2026-10-01", to: "2026-10-31" });
    expect(Object.values(args).filter((v) => /^\d{4}-/.test(String(v))).sort()).toEqual(["2026-10-01", "2026-10-31"]);
  });

  it("the earnings chart read is the Earnings page's pinned no-filter read, so both share one cache entry", () => {
    const earnings = buildEarningsQuery(earningsInitial(TODAY))!;
    const range = earningsInitial(TODAY).range!;
    expect(ARGS.earningsChart({ tab: "earnings", ...range })).toEqual(earnings.earningsChart);
    expect(ARGS.earningsChart({ tab: "earnings", ...range })).not.toHaveProperty("filter");
  });

  it("revenue asks for net, which the relay leaves out otherwise", () => {
    expect(ARGS.revenue({ tab: "earnings", from: "2026-10-01", to: "2026-10-31" })).toEqual({ from: "2026-10-01", to: "2026-10-31", group_by: "kind", include_net: true });
  });
});

describe("kindTiles", () => {
  it.each([
    ["no rows", [], [0, 0, 0, 0, 0], [0, 0, 0, 0, 0]],
    ["kinds land in their tile; unknown kinds count in Total only", [
      { kind: "subscription", total_cents: 100, net_cents: 80 }, { kind: "rebill", total_cents: 50, net_cents: 40 },
      { kind: "tip_post", total_cents: 7, net_cents: 5 }, { kind: "custom", total_cents: 3, net_cents: 2 },
      { kind: "ppv_post", total_cents: 9, net_cents: 7 }, { kind: "mystery", total_cents: 1000, net_cents: 800 },
      { kind: null, total_cents: 1, net_cents: 1 },
    ], [1170, 150, 7, 3, 9], [935, 120, 5, 2, 7]],
    ["a row without net leaves its tiles and Total without net", [
      { kind: "tip", total_cents: 10 }, { kind: "ppv_post", total_cents: 9, net_cents: 7 },
    ], [19, 0, 10, 0, 9], [null, 0, null, 0, 7]],
  ])("%s", (_k, rows, gross, net) => {
    const tiles = kindTiles(rows);
    expect(tiles.map((t) => t.label)).toEqual(["Total", "Subscriptions", "Tips", "Messages", "Posts"]);
    expect(tiles.map((t) => t.gross)).toEqual(gross);
    expect(tiles.map((t) => t.net)).toEqual(net);
  });
});

describe("retention and refunds", () => {
  const SNAP = {
    periodStart: "2026-11-23T00:00:00.000Z", paidActiveFansCount: 1234, paidNewFansCount: 5, paidChurnedFansCount: 0,
    paidFanChurnRate: 0.125, revenueCurrent: 123.45, revenueLost: null, ltvSimple: 0,
  };

  it("retention tiles show Fanvue's numbers as sent; a missing dollar amount is a dash, a zero stays zero", () => {
    expect(retentionTiles(SNAP).map((t) => [t.label, t.value])).toEqual([
      ["Active paid fans", "1,234"], ["New paid fans", "5"], ["Churned paid fans", "0"], ["Churn rate", "12.5%"],
      ["Revenue", "$123.45"], ["Revenue lost", "—"], ["Fan lifetime value", "$0"],
    ]);
  });

  it.each([["refund", "Refund"], ["chargeback", "Chargeback"], ["other", "other"], [null, "—"]] as const)("source %s reads %s", (source, want) => {
    expect(refundKind({ source })).toBe(want);
  });

  it.each([
    ["more with a cursor pages on", { hasMore: true, nextCursor: "abc" }, "abc"],
    ["no more stops", { hasMore: false, nextCursor: null }, null],
    ["more without a cursor stops rather than re-reading page one", { hasMore: true, nextCursor: null }, null],
    ["a stray cursor without more stops", { hasMore: false, nextCursor: "abc" }, null],
  ] as const)("next cursor: %s", (_k, last, want) => {
    expect(nextCursor(last)).toBe(want);
  });

  it("only the retention tab has no date range: Fanvue sends weekly snapshots, not a window", () => {
    expect(["earnings", "subscribers", "top", "retention", "refunds"].filter((t) => !usesRange(t as InsightsState["tab"]))).toEqual(["retention"]);
  });
});
