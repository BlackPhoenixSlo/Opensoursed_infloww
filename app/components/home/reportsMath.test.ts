import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PerModelRow } from "@/hooks/useStats";

import {
  type ColCtx, type CreatorSort, type RevResp, CREATOR_SORT, DEFAULT_RANGE, STAT_COLS, sortCreators, agencyCentsOf, cellCsv, cellText, chargebacksCents, colSubtotals, colTotal,
  creatorDayRows, creatorRows, datePresets,
  dailyOf, daysFrom, forGrowth, grossOf, netOf, oneCurrency, rollUp, sumKinds, totalGrowthOf, totalOf, viewOf,
} from "./reportsMath";
import { referralsGap } from "@/hooks/useReferrals";
import { netMissingNote } from "./netMissingNote";

const col = (key: string) => STAT_COLS.find((c) => c.key === key)!;
const gross: ColCtx = { hours: 24, agencyCents: 10_000, net: false, endsNow: true };
const netCtx: ColCtx = { ...gross, net: true };

describe("rollUp", () => {
  it.each([
    ["day, month boundary", ["2026-01-31", "2026-02-01"], [1, 2], "day",
      [{ label: "Jan 31", value: 1 }, { label: "Feb 1", value: 2 }]],
    ["day, year boundary", ["2026-12-31", "2027-01-01"], [3, 4], "day",
      [{ label: "Dec 31", value: 3 }, { label: "Jan 1", value: 4 }]],
    ["week, seven days from the first, month boundary",
      ["2026-01-28", "2026-01-29", "2026-01-30", "2026-01-31", "2026-02-01", "2026-02-02", "2026-02-03", "2026-02-04"],
      [1, 1, 1, 1, 1, 1, 1, 5], "week",
      [{ label: "Jan 28", value: 7 }, { label: "Feb 4", value: 5, partial: "1 of 7 days" }]],
    ["week, year boundary", daysFrom("2026-12-26", "2027-01-02"), [1, 2, 3, 4, 5, 6, 7, 8], "week",
      [{ label: "Dec 26", value: 28 }, { label: "Jan 2", value: 8, partial: "1 of 7 days" }]],
    ["week, whole weeks: none partial", daysFrom("2026-01-01", "2026-01-14"), Array(14).fill(1), "week",
      [{ label: "Jan 1", value: 7 }, { label: "Jan 8", value: 7 }]],
    ["month, month boundary", ["2026-01-30", "2026-01-31", "2026-02-01"], [1, 2, 3], "month",
      [{ label: "Jan 26", value: 3, partial: "2 of 31 days" }, { label: "Feb 26", value: 3, partial: "1 of 28 days" }]],
    ["month, year boundary", ["2026-12-31", "2027-01-01", "2027-01-02"], [5, 1, 1], "month",
      [{ label: "Dec 26", value: 5, partial: "1 of 31 days" }, { label: "Jan 27", value: 2, partial: "2 of 31 days" }]],
    ["month, a whole leap February", daysFrom("2028-02-01", "2028-02-29"), Array(29).fill(1), "month",
      [{ label: "Feb 28", value: 29 }]],
    ["missing values count 0", ["2026-01-01", "2026-01-02"], [7], "day",
      [{ label: "Jan 1", value: 7 }, { label: "Jan 2", value: 0 }]],
  ] as const)("%s", (_name, days, values, p, want) => {
    expect(rollUp([...days], [...values], p)).toEqual(want);
  });

  it("reuses cached UTC formatters instead of calling Date.toLocaleString per bucket", () => {
    const days = daysFrom("2026-01-01", "2026-01-30");
    const vals = days.map((_, i) => i * 100);
    rollUp(days, vals, "day");
    const toLoc = vi.spyOn(Date.prototype, "toLocaleString");
    const toLocDate = vi.spyOn(Date.prototype, "toLocaleDateString");
    const dtf = vi.spyOn(Intl, "DateTimeFormat");
    try {
      expect(rollUp(days, vals, "day")[0].label).toBe("Jan 1");
      expect(rollUp(days, vals, "week")[0].label).toBe("Jan 1");
      expect(rollUp(days, vals, "month")[0].label).toBe("Jan 26");
      expect(rollUp(["2026-01-01T00:00", "2026-01-01T13:00"], [1, 2], "hour").map((p) => p.label))
        .toEqual(["Jan 1 12 AM", "Jan 1 1 PM"]);
      expect(toLoc).not.toHaveBeenCalled();
      expect(toLocDate).not.toHaveBeenCalled();
      expect(dtf).not.toHaveBeenCalled();
    } finally {
      toLoc.mockRestore();
      toLocDate.mockRestore();
      dtf.mockRestore();
    }
  });
});

describe("daysFrom", () => {
  it.each([
    ["from unset", null, "2026-01-02", []],
    ["to unset", "2026-01-01", null, []],
    ["both unset", null, null, []],
    ["inverted range", "2026-01-05", "2026-01-01", []],
    ["one day", "2026-03-01", "2026-03-01", ["2026-03-01"]],
    ["year boundary", "2026-12-30", "2027-01-02", ["2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02"]],
    ["leap day", "2028-02-28", "2028-03-01", ["2028-02-28", "2028-02-29", "2028-03-01"]],
  ] as const)("%s", (_name, from, to, want) => {
    expect(daysFrom(from, to)).toEqual(want);
  });
});

describe("sumKinds", () => {
  const qs: { data?: RevResp }[] = [
    { data: { rows: [
      { day: null, kind: "subscription", total_cents: 1000, count: 1, net_cents: 800 },
      { day: null, kind: "rebill", total_cents: 500, count: 1, net_cents: 400 },
      { day: null, kind: "tip", total_cents: 300, count: 1, net_cents: null as unknown as number },
      { day: null, kind: "ppv_post", total_cents: 200, count: 1 },
    ] } },
    { data: { rows: [{ day: null, kind: "referral", total_cents: 50, count: 1, net_cents: 40 }, { day: null, kind: null, total_cents: 7, count: 1, net_cents: 5 }] } },
    { data: { rows: [{ day: null, kind: "ppv_stream", total_cents: 11, count: 1, net_cents: 9 }] } },
    {},
  ];
  const reversed = [{ data: { rows: [
    { day: null, kind: "ppv_message", total_cents: 2888, count: 2, net_cents: 2310 },
    { day: null, kind: "tip", total_cents: 100, count: 1 },
  ] } }, {}];
  it.each([
    ["gross", grossOf, { subscriptions: 1500, tips: 300, posts: 200, messages: 0, referrals: 50, other: 18 }, 2068, -2988],
    ["net (net_cents null or absent → 0)", netOf, { subscriptions: 1200, tips: 0, posts: 0, messages: 0, referrals: 40, other: 14 }, 1254, -2310],
  ] as const)("%s: channels sum to the total; Chargebacks below zero, apart", (_name, money, want, total, cb) => {
    const b = sumKinds(qs, money);
    expect(b).toEqual(want);
    expect(totalOf(b)).toBe(total);
    expect(chargebacksCents(reversed, money)).toBe(cb);
  });
  it("no reversals: Chargebacks $0, not -0", () => expect(Object.is(chargebacksCents([{}], grossOf), 0)).toBe(true));
});

describe("dailyOf", () => {
  const days = ["2026-01-01", "2026-01-02"];
  const earned: RevResp = { rows: [{ day: "2026-01-01", kind: null, total_cents: 1500, count: 2, by_kind: [
    { kind: "subscription", total_cents: 1000, count: 1 }, { kind: "ppv_stream", total_cents: 500, count: 1 },
  ] }] };
  const d = dailyOf([{ data: earned }], days, grossOf);
  it("streams count in the day total", () => expect(d.total).toEqual([1500, 0]));
  it("no stream channel: subscriptions alone", () => expect(d.byChan("subscriptions")).toEqual([1000, 0]));
});

describe("cellCsv", () => {
  const m = {
    account_id: "a1", display_name: 'Ann, "the" Best', currency: "USD", total_revenue_cents: 123_456, total_net_revenue_cents: 98_765,
    revenue_by_kind: { tip: 1999, subscription: 1000, ppv: 500 }, avg_reply_seconds: 185, messages_sent: 1234,
  } as unknown as PerModelRow;
  it.each([
    ["usd total in dollars, two decimals", "totalEarnings", gross, 1234.56],
    ["usd total, net read", "totalEarnings", netCtx, 987.65],
    ["usd with no net read while net is on → empty", "tips", netCtx, ""],
    ["usd per kind, gross", "tips", gross, 19.99],
    ["pct rounded to two decimals", "engagementEarningsRatio", gross, 249.9],
    ["dur as text", "replyTime", gross, "3m 05s"],
    ["int as a number", "messagesSent", gross, 1234],
  ] as const)("%s", (_name, key, ctx, want) => {
    expect(cellCsv(col(key), m, ctx)).toEqual(want);
  });
  it("Message counts paid customs with the PPVs, as the Earnings summary's Messages tile (it left them out)", () => {
    const c = { ...m, revenue_by_kind: { tip: 1999, subscription: 1000, ppv: 500, custom: 15_000 },
      net_revenue_by_kind: { tip: 1599, subscription: 800, ppv: 400, custom: 12_000 } } as unknown as PerModelRow;
    expect([cellCsv(col("message"), c, gross), cellCsv(col("message"), c, netCtx)]).toEqual([155, 124]);
    expect(cellCsv(col("engagementEarningsRatio"), c, gross)).toEqual(1749.9);
    expect(cellCsv(col("engagementEarningsRatio"), c, netCtx)).toEqual(1749.88);
    expect([colTotal(col("message"), [c, c], gross), colTotal(col("message"), [c, c], netCtx)]).toEqual([31_000, 24_800]);
  });
  it("Tips and Message leave out what the summary's channels do (other_by_kind: streams), in both bases", () => {
    const c = { ...m, revenue_by_kind: { tip: 1999, subscription: 1000, ppv: 500, custom: 100 },
      net_revenue_by_kind: { tip: 1599, subscription: 800, ppv: 400, custom: 80 },
      other_by_kind: { tip: 999, ppv: 300 }, net_other_by_kind: { tip: 799, ppv: 240 } } as unknown as PerModelRow;
    expect(["tips", "message"].map((k) => [cellCsv(col(k), c, gross), cellCsv(col(k), c, netCtx)]))
      .toEqual([[10, 8], [3, 2.4]]);
    expect(cellCsv(col("engagementEarningsRatio"), c, gross)).toEqual(130);
  });
  it("leaves quoting to the writer: a name with commas and quotes stays verbatim", () => {
    expect(creatorRows([col("totalEarnings")], [m], gross)).toEqual([
      ["Creator", "Total earnings"],
      ['Ann, "the" Best', 1234.56],
    ]);
  });
});

describe("per-model money in each Creator's currency", () => {
  const usd = { account_id: "a1", currency: "USD", total_revenue_cents: 10_000, total_net_revenue_cents: 8000,
    revenue_by_kind: { tip: 10_000 } } as unknown as PerModelRow;
  const eur = { ...usd, account_id: "a2", currency: "EUR", total_revenue_cents: 261, total_net_revenue_cents: 209,
    revenue_by_kind: { tip: 261 } } as unknown as PerModelRow;
  const mixed = { ...eur, account_id: "a3", currency: null } as unknown as PerModelRow;
  const rows = [usd, eur, mixed];
  it("USD totals count USD Creators only", () => {
    expect(colTotal(col("totalEarnings"), rows, gross)).toBe(10_000);
    expect(agencyCentsOf(rows, false)).toBe(10_000);
    expect(agencyCentsOf(rows, true)).toBe(8000);
  });
  it("other currencies sum per currency, a mixed-currency Creator left out", () => {
    expect(colSubtotals(col("totalEarnings"), rows, gross)).toEqual([{ currency: "EUR", cents: 261 }]);
    expect(colSubtotals(col("totalEarnings"), [usd], gross)).toEqual([]);
  });
  it("one EUR Creator: the total is in EUR and nothing is left for subtotals", () => {
    expect(colTotal(col("totalEarnings"), [eur], gross, "EUR")).toBe(261);
    expect(colSubtotals(col("totalEarnings"), [eur], gross, "EUR")).toEqual([]);
    expect(colTotal(col("totalEarnings"), [eur], gross)).toBe(0);
  });
  it("each Creator's cell reads in its own currency", () => {
    expect(cellText(col("totalEarnings"), usd, gross)).toBe("$100");
    expect(cellText(col("totalEarnings"), eur, gross)).toBe("€2.61");
    expect(cellText(col("totalEarnings"), mixed, gross)).toBe("—");
    expect(cellText(col("avgHourlyEarnings"), eur, gross)).toBe("€0.11");
    expect(cellCsv(col("totalEarnings"), eur, gross)).toBe("2.61 EUR");
    expect(cellCsv(col("totalEarnings"), mixed, gross)).toBe("");
  });
  it("Contribution % is a USD share: a non-USD Creator has none", () => {
    const ctx = { ...gross, agencyCents: agencyCentsOf(rows, false) };
    expect(cellText(col("contributionPercent"), usd, ctx)).toBe("100.00%");
    expect(cellText(col("contributionPercent"), eur, ctx)).toBe("-");
  });
});

describe("netMissingNote", () => {
  it.each([
    [1, "Net", "1 sale in this period has no net figure from OnlyFans yet, so Net leaves it out."],
    [3, "Net", "3 sales in this period have no net figure from OnlyFans yet, so Net leaves them out."],
    [1, "net earnings", "1 sale in this period has no net figure from OnlyFans yet, so net earnings leave it out."],
    [3, "net earnings", "3 sales in this period have no net figure from OnlyFans yet, so net earnings leave them out."],
  ] as const)("%i %s", (n, noun, want) => {
    expect(netMissingNote(n, noun)).toBe(want);
  });
});

describe("oneCurrency: every read a view combines resolves one currency", () => {
  const read = (currency: string | null | undefined, cents: number, subtotals?: { currency: string; cents: number }[]) =>
    ({ data: { rows: cents ? [{ day: null, kind: "tip", total_cents: cents, count: 1, net_cents: cents }] : [], currency, subtotals } });
  const refs = read("USD", 5000);
  it.each([
    ["EUR sales + USD referrals: USD rows only, the EUR beside", [read("EUR", 10000), refs], [], "USD", true, 5000,
      [{ currency: "EUR", cents: 10000 }]],
    ["USD now vs EUR before: no growth", [read("USD", 20000)], [read("EUR", 10000)], "USD", false, 20000, []],
    ["EUR both windows, empty referrals: EUR, growth", [read("EUR", 10000), read("USD", 0)], [read("EUR", 5000)], "EUR", true, 10000, []],
    ["a mixed Cell merge keeps its USD rows, its EUR subtotal beside", [read(null, 100, [{ currency: "USD", cents: 100 },
      { currency: "EUR", cents: 8000 }])], [], "USD", true, 100, [{ currency: "EUR", cents: 8000 }]],
    ["older relay (no currency) counts as USD", [read(undefined, 300)], [read("USD", 100)], "USD", true, 300, []],
    ["no money anywhere: the fallback", [read("EUR", 0)], [], "GBP", true, 0, []],
  ] as const)("%s", (_n, now, prior, cur, growth, kept, others) => {
    const one = oneCurrency(now, prior, "GBP");
    expect([one.cur, one.growth]).toEqual([cur, growth]);
    expect(totalOf(sumKinds(one.reads(now), grossOf))).toBe(kept);
    expect(one.others(now, false)).toEqual(others);
  });
  it("reversals' other currencies carry the chargeback sign", () => {
    const now = [read("USD", 100), read("EUR", 2000)];
    expect(oneCurrency(now, [], "USD").others(now.slice(1), true, -1)).toEqual([{ currency: "EUR", cents: -2000 }]);
  });
});

describe("creatorDayRows", () => {
  const ann = { account_id: "a1", display_name: "Ann" } as unknown as PerModelRow;
  const bob = { account_id: "b2", display_name: "" } as unknown as PerModelRow;
  const earned: Record<string, RevResp> = {
    a1: { rows: [{ day: "2026-01-01", kind: null, total_cents: 1800, count: 3, net_cents: 1440, by_kind: [
      { kind: "subscription", total_cents: 1000, count: 1, net_cents: 800 },
      { kind: "ppv", total_cents: 500, count: 1, net_cents: 400 },
      { kind: "tip_stream", total_cents: 300, count: 1, net_cents: 240 },
    ] }] },
    b2: { rows: [] },
  };
  const reversed: Record<string, RevResp> = {
    a1: { rows: [{ day: "2026-01-02", kind: null, total_cents: 2888, count: 1, net_cents: 2310 }] }, b2: { rows: [] },
  };
  const read = (id: string) => Promise.resolve({ earned: earned[id], reversed: reversed[id] });
  const header = ["Creator", "Day", "Total earnings (excl. referrals)", "Subscription", "Tips", "Posts", "Messages", "Other",
    "Chargebacks"];
  it.each([
    ["gross", false, [
      header,
      ["Ann", "2026-01-01", 18, 10, 0, 0, 5, 3, 0],
      ["Ann", "2026-01-02", 0, 0, 0, 0, 0, 0, -28.88],
      ["b2", "2026-01-01", 0, 0, 0, 0, 0, 0, 0],
      ["b2", "2026-01-02", 0, 0, 0, 0, 0, 0, 0],
    ]],
    ["net", true, [
      header,
      ["Ann", "2026-01-01", 14.4, 8, 0, 0, 4, 2.4, 0],
      ["Ann", "2026-01-02", 0, 0, 0, 0, 0, 0, -23.1],
      ["b2", "2026-01-01", 0, 0, 0, 0, 0, 0, 0],
      ["b2", "2026-01-02", 0, 0, 0, 0, 0, 0, 0],
    ]],
  ] as const)("%s: header order (no Referrals), a row per Creator per day", async (_name, net, want) => {
    expect(await creatorDayRows([ann, bob], ["2026-01-01", "2026-01-02"], net, read)).toEqual(want);
  });
  it.each([false, true])("net=%s: Total earnings == the columns before Chargebacks (Other keeps streams)", async (net) => {
    for (const r of (await creatorDayRows([ann, bob], ["2026-01-01", "2026-01-02"], net, read)).slice(1)) {
      const cols = r.slice(3, -1) as number[];
      expect(Math.round(cols.reduce((a, c) => a + c, 0) * 100)).toBe(Math.round((r[2] as number) * 100));
    }
  });
  it("an EUR Creator's day amounts carry EUR like the Total export", async () => {
    const eur = (id: string) => Promise.resolve({ earned: { ...earned[id], currency: "EUR" }, reversed: { ...reversed[id], currency: "EUR" } });
    expect((await creatorDayRows([ann], ["2026-01-01", "2026-01-02"], false, eur)).slice(1)).toEqual([
      ["Ann", "2026-01-01", "18.00 EUR", "10.00 EUR", "0.00 EUR", "0.00 EUR", "5.00 EUR", "3.00 EUR", "0.00 EUR"],
      ["Ann", "2026-01-02", "0.00 EUR", "0.00 EUR", "0.00 EUR", "0.00 EUR", "0.00 EUR", "0.00 EUR", "-28.88 EUR"],
    ]);
  });
});

describe("datePresets", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date("2026-03-15T12:00:00Z")); });
  afterEach(() => { vi.useRealTimers(); });
  it("the bundle's presets in order, Last N days through today, the five months before whole", () => {
    expect(datePresets("UTC")).toEqual([
      { key: "custom", label: "Custom", days: ["2026-03-09", "2026-03-15"] },
      { key: "last7", label: "Last 7 days", days: ["2026-03-09", "2026-03-15"] },
      { key: "last30", label: "Last 30 days", days: ["2026-02-14", "2026-03-15"] },
      { key: "last90", label: "Last 90 days", days: ["2025-12-16", "2026-03-15"] },
      { key: "last365", label: "Last 365 days", days: ["2025-03-16", "2026-03-15"] },
      { key: "year", label: "2026", days: ["2026-01-01", "2026-03-15"] },
      { key: "month", label: "March", days: ["2026-03-01", "2026-03-15"] },
      { key: "month-1", label: "February", days: ["2026-02-01", "2026-02-28"] },
      { key: "month-2", label: "January", days: ["2026-01-01", "2026-01-31"] },
      { key: "month-3", label: "December", days: ["2025-12-01", "2025-12-31"] },
      { key: "month-4", label: "November", days: ["2025-11-01", "2025-11-30"] },
      { key: "month-5", label: "October", days: ["2025-10-01", "2025-10-31"] },
    ]);
  });
  it("DEFAULT_RANGE is Last 30 days", () => {
    expect(datePresets("UTC").find((p) => p.key === DEFAULT_RANGE)?.label).toBe("Last 30 days");
  });
});

describe("viewOf", () => {
  const ok = { isError: false, isPending: false };
  const pending = { isError: false, isPending: true };
  const failed = { isError: true, isPending: false };
  it.each([
    ["no reads, rows", [], true, "ready"],
    ["no reads, no rows", [], false, "empty"],
    ["all answered, rows", [ok, ok], true, "ready"],
    ["all answered, no rows", [ok, ok], false, "empty"],
    ["one pending", [ok, pending], true, "loading"],
    ["pending beats empty", [pending], false, "loading"],
    ["an error beats a pending read before it", [pending, failed], true, "error"],
    ["an error beats empty", [failed], false, "error"],
  ] as const)("%s", (_name, reads, hasRows, want) => {
    expect(viewOf(reads, hasRows)).toBe(want);
  });
});

describe("referrals gaps and the growth they allow (#6, #19)", () => {
  const ok = { isSuccess: true, isError: false };
  const whole = { ...ok, data: { rows: [{ account_id: "a", total_cents: 0, by_day: [] }], unavailable: [] } };
  const some = { ...ok, data: { rows: [{ account_id: "a", total_cents: 5, by_day: [] }], unavailable: ["b"] } };
  const all = { ...ok, data: { rows: [], unavailable: ["a", "b"] } };
  const failed = { isSuccess: false, isError: true, data: undefined };
  const pending = { isSuccess: false, isError: false, data: undefined };
  it.each([
    ["a whole answer", whole, "none"],
    ["an answer missing some Creators", some, "some"],
    ["an answer missing every Creator", all, "all"],
    ["a failed read", failed, "all"],
    ["a pending read", pending, "none"],
  ])("%s: gap %s", (_n, q, gap) => {
    expect(referralsGap(q)).toBe(gap);
  });

  it.each([
    ["both whole", whole, whole, "whole"],
    ["this window pending", pending, whole, "pending"],
    ["the window before pending", whole, pending, "pending"],
    ["both pending", pending, pending, "pending"],
    ["this window failed", failed, whole, "exclReferrals"],
    ["the window before failed", whole, failed, "exclReferrals"],
    ["some Creators missing", some, whole, "exclReferrals"],
    ["every Creator missing", whole, all, "exclReferrals"],
    ["one pending, the other failed: the failure is said", pending, failed, "exclReferrals"],
  ])("totalGrowthOf, %s: %s", (_n, now, before, want) => {
    expect(totalGrowthOf(now, before)).toBe(want);
  });

  const sums = { subscriptions: 100, tips: 0, posts: 0, messages: 0, referrals: 30, other: 0, total: 130 };
  const perf = { subscriptions: 100, tips: 0, posts: 0, messages: 0, referrals: 30, other: 0 };
  const noRefs = { subscriptions: 100, tips: 0, posts: 0, messages: 0, other: 0 };
  it.each([
    ["whole: every sum", sums, "whole", sums],
    ["exclReferrals: no Referrals, Total without referrals (#22)", sums, "exclReferrals", { ...noRefs, total: 100 }],
    ["pending: no Referrals and no Total yet (#35)", sums, "pending", noRefs],
    ["exclReferrals, no Total (Creator performance): no Referrals", perf, "exclReferrals", noRefs],
    ["pending, no Total (Creator performance): no Referrals", perf, "pending", noRefs],
  ] as const)("forGrowth, %s", (_n, input, mode, want) => {
    expect(forGrowth(input, mode)).toEqual(want);
  });
});

describe("sortCreators", () => {
  const win = (spent: number, of_subs: number) => ({ of_subs, spent, source: "ws", seen: of_subs, deleted: 0, new_fans: 0,
    returning: 0, usd: null, partial: false });
  const nss = (w: ReturnType<typeof win> | null) => ({ covered_since: null, "24h": w, "48h": w, "7d": w, "30d": w });
  const row = (id: string, name: string, tips: number | null, spent: ReturnType<typeof nss> | undefined) => ({
    account_id: id, display_name: name, currency: "USD", revenue_by_kind: tips == null ? undefined : { tip: tips },
    total_revenue_cents: 0, total_net_revenue_cents: 0, new_subs_count: tips == null ? 0 : 1, new_subs_spent: spent,
  }) as unknown as PerModelRow;
  const rows = [
    row("a", "Cara", 300, nss(win(12, 40))),
    row("b", "Abe", 900, nss(win(3, 10))),
    row("c", "Bea", null, nss(null)),
    row("d", "Dan", 100, nss(win(0, 0))),
    row("e", "Eve", 500, undefined),
  ];
  const ids = (sort: CreatorSort | null, ctx: ColCtx = gross) => sortCreators(rows, STAT_COLS, ctx, sort).map((m) => m.account_id);

  it.each<[string, CreatorSort | null, string[]]>([
    ["no sort keeps the given order", null, ["a", "b", "c", "d", "e"]],
    ["creator name A→Z", { key: CREATOR_SORT, desc: false }, ["b", "c", "a", "d", "e"]],
    ["creator name Z→A", { key: CREATOR_SORT, desc: true }, ["e", "d", "a", "c", "b"]],
    ["numeric column, high first", { key: "tips", desc: true }, ["b", "e", "a", "d", "c"]],
    ["numeric column, low first", { key: "tips", desc: false }, ["c", "d", "a", "e", "b"]],
    ["New subs → spent: equal shares keep order, placeholders last",
      { key: "newSubsSpent", desc: true }, ["a", "b", "c", "d", "e"]],
    ["unknown column keeps the given order", { key: "nope", desc: true }, ["a", "b", "c", "d", "e"]],
  ])("%s", (_name, sort, want) => {
    expect(ids(sort)).toEqual(want);
  });

  it("New subs → spent sorts numerically, not by its text (\"12/40\" vs \"3/10\")", () => {
    const r = [row("a", "A", 1, nss(win(12, 40))), row("b", "B", 1, nss(win(4, 10))), row("c", "C", 1, nss(null))];
    const by = (desc: boolean) => sortCreators(r, STAT_COLS, gross, { key: "newSubsSpent", desc }).map((m) => m.account_id);
    expect(by(true)).toEqual(["b", "a", "c"]);
    expect(by(false)).toEqual(["a", "b", "c"]);
  });

  it("New subs → spent on a past range is all placeholders: order kept", () => {
    expect(ids({ key: "newSubsSpent", desc: true }, { ...gross, endsNow: false })).toEqual(["a", "b", "c", "d", "e"]);
  });
});
