import { describe, expect, it } from "vitest";

import { type FanChatMediaItem } from "@/hooks/useFanChatMedia";
import { type PpvHistoryItem } from "@/hooks/useFanPpvHistory";
import {
  buildSaleRows, chartGeometry, chartStatus, fmtChartDate, fmtSummDollars, formatAccounting, ppvStats,
  ppvTimeline, priceMatchScore, salesSummary, shouldPageUnsold, smoothPath, spendDetail, spendKindLabel, timelineWindow, tipAvgCents, totalSpendText,
  boughtChart, unsoldOf, yTicks, type PpvPoint,
} from "./fanDrawerSales";

const tx = (id: number, cents: number, at: string, extra: Partial<PpvHistoryItem> = {}): PpvHistoryItem => ({
  transaction_id: id, message_id: null, price_cents: cents,
  net_cents: null, fee_cents: null, vat_cents: null,
  purchased_at: at, sent_at: null, sent_by_employee_id: null, employee_name: null, employee_color: null,
  ...extra,
});
const media = (id: number, dollars: number, at: string, extra: Partial<FanChatMediaItem> = {}): FanChatMediaItem => ({
  id, text: `m${id}`, price: dollars, isFree: dollars === 0, isOpened: true, isFromQueue: false,
  mediaCount: 1, createdAt: at, media: [{ id, type: "photo", files: { thumb: { url: `t${id}` } } }], ...extra,
});
const matched = (m: FanChatMediaItem[], l: PpvHistoryItem[]) =>
  buildSaleRows(m, l, 2).map((r) => [r.key, r.thumbs.length ? r.ofMessageId : null]);

describe("priceMatchScore", () => {
  it.each<[string, number, PpvHistoryItem, "strict" | "loose" | null]>([
    ["exact", 1800, tx(1, 1800, "x"), "strict"],
    ["±2¢ rounding", 1800, tx(1, 1802, "x"), "strict"],
    ["3¢ off is loose, not strict", 1800, tx(1, 1803, "x"), "loose"],
    ["ledger VAT-inclusive (amount − vat)", 1800, tx(1, 2016, "x", { vat_cents: 216 }), "strict"],
    ["ledger ex-VAT (amount + vat)", 1800, tx(1, 1600, "x", { vat_cents: 200 }), "strict"],
    ["net + fee", 1800, tx(1, 2500, "x", { net_cents: 1440, fee_cents: 360 }), "strict"],
    ["within 10% → loose", 1800, tx(1, 1700, "x"), "loose"],
    ["beyond 10% → none", 1800, tx(1, 1500, "x"), null],
    ["zero ledger price never loose", 100, tx(1, 0, "x"), null],
  ])("%s", (_name, ofCents, it_, want) => {
    expect(priceMatchScore(ofCents, it_)).toBe(want);
  });
});

describe("buildSaleRows", () => {
  it.each<[string, FanChatMediaItem[], PpvHistoryItem[], (string | number | null)[][]]>([
    ["message_id match first, over a nearer price match",
      [media(10, 18, "2026-05-01T10:00:00Z"), media(11, 25, "2026-04-01T10:00:00Z")],
      [tx(1, 1800, "2026-05-01T10:00:00Z", { message_id: 11 })],
      [["tx-1", 11]]],
    ["explicit sale missing from the gallery stays unmatched",
      [media(22, 18, "2026-05-01T10:00:00Z")],
      [tx(1, 1800, "2026-05-01T10:00:00Z", { message_id: 21 })],
      [["tx-1", null]]],
    ["an older explicit sale claims media before a newer fuzzy sale",
      [media(22, 18, "2026-05-01T10:00:00Z")],
      [tx(1, 1800, "2026-05-01T11:00:00Z"), tx(2, 1800, "2026-05-01T10:00:00Z", { message_id: 22 })],
      [["tx-1", null], ["tx-2", 22]]],
    ["strict beats loose even when loose is nearer in time",
      [media(10, 17, "2026-05-01T10:00:00Z"), media(11, 18, "2026-04-01T10:00:00Z")],
      [tx(1, 1800, "2026-05-01T10:00:00Z")],
      [["tx-1", 11]]],
    ["loose only when no strict exists",
      [media(10, 17, "2026-05-01T10:00:00Z")],
      [tx(1, 1800, "2026-05-01T10:00:00Z")],
      [["tx-1", 10]]],
    ["nearest time wins among strict",
      [media(10, 18, "2026-05-01T08:00:00Z"), media(11, 18, "2026-05-01T11:00:00Z")],
      [tx(1, 1800, "2026-05-01T10:00:00Z")],
      [["tx-1", 11]]],
    ["each gallery item claimed once (two same-price same-day ledger rows)",
      [media(10, 18, "2026-05-01T09:00:00Z")],
      [tx(1, 1800, "2026-05-01T10:00:00Z"), tx(2, 1800, "2026-05-01T09:30:00Z")],
      [["tx-1", 10], ["tx-2", null]]],
    ["newest-first order",
      [],
      [tx(1, 500, "2026-01-01T00:00:00Z"), tx(2, 500, "2026-03-01T00:00:00Z"), tx(3, 500, "2026-02-01T00:00:00Z")],
      [["tx-2", null], ["tx-3", null], ["tx-1", null]]],
  ])("%s", (_name, m, l, want) => {
    expect(matched(m, l)).toEqual(want);
  });

  it("ledger-only rows when the gallery is empty keep the accounting", () => {
    const [row] = buildSaleRows([], [tx(7, 1800, "2026-05-01T10:00:00Z", {
      message_id: 99, net_cents: 1440, fee_cents: 360, employee_name: "Kay", employee_color: "#f00",
    })], 2);
    expect(row).toEqual({
      key: "tx-7", ofMessageId: 99, text: "", priceCents: 1800, purchasedAt: "2026-05-01T10:00:00Z",
      thumbs: [], netCents: 1440, feeCents: 360, vatCents: null, employeeName: "Kay", employeeColor: "#f00", mediaId: null,
    });
  });
});

describe("unsoldOf", () => {
  it("uses the same purchase evidence as the chart", () => {
    const all = [1, 2, 3, 4, 5].map((id) =>
      media(id, 10, `2026-01-0${id}T00:00:00Z`, { isOpened: false }));
    const points = ppvTimeline(all, [all[4]], [tx(1, 1000, all[3].createdAt, { message_id: 4 })], 2);
    expect(unsoldOf(points, all).map((item) => item.id)).toEqual([3, 2]);
  });

  it.each([[0, 0, false], [1, 0, true], [1, 1, true], [1, 2, false], [5, 0, false]])(
    "after %i pages and %i unsold PPVs, page automatically: %s", (pages, count, more) => {
      expect(shouldPageUnsold(pages, count)).toBe(more);
    },
  );
});

describe("Creator money reads in its native currency, USD path unchanged", () => {
  const summary = {
    count: 1, max_cents: 1234, avg_cents: 1234, tips_cents: 0, messages_cents: 1234, posts_cents: 0, total_cents: 2234,
  };

  it("fan totals and spend details follow the response currency", () => {
    expect(fmtSummDollars(null, 26100, "USD")).toBe("$261");
    expect(fmtSummDollars(null, 26100, "EUR")).toBe("€261.00");
    expect(fmtSummDollars(12, 0, "EUR")).toBe("—");
    expect(fmtSummDollars(null, 26100, null)).toBe("—");
    expect(spendDetail({ kind: "tip", cents: 1234, at: null }, "USD", "amount")).toBe("Tip | $12.34");
    expect(spendDetail({ kind: "tip", cents: 1234, at: null }, "CLP", "amount")!.replace(/\u00a0/g, " ")).toBe("Tip | CLP 1,234");
  });

  it("native Total spend is the whole summary total, subscriptions included; USD keeps the stored figure", () => {
    const withTotal = (total_cents: number) => ({ ...summary, messages_cents: 0, total_cents });
    expect(totalSpendText(0, withTotal(1000), "EUR")).toBe("€10.00");
    expect(totalSpendText(0, withTotal(1000), null)).toBe("—");
    expect(totalSpendText(4000, withTotal(1), "USD")).toBe("$40");
    expect(totalSpendText(0, undefined, "EUR")).toBe("—");
  });

  it("sale accounting never prints a bare $ for a non-USD Creator", () => {
    const row = { netCents: 209, feeCents: 52, vatCents: null } as Parameters<typeof formatAccounting>[0];
    expect(formatAccounting(row, "USD")).toBe("net $2.09 · fee $0.52");
    expect(formatAccounting(row, "EUR")).toBe("net €2.09 · fee €0.52");
  });
});

const pt = (key: string, cents: number, at: string | null, bought = true, purchasedAt: string | null = null): PpvPoint => ({
  key, ofMessageId: null, mediaId: null, text: "", priceCents: cents, purchasedAt, thumbs: [],
  netCents: null, feeCents: null, vatCents: null, employeeName: null, employeeColor: null,
  at, bought, counts: { photo: 0, video: 0, audio: 0, gif: 0 },
});

describe("ppvTimeline", () => {
  const view = (pts: PpvPoint[]) => pts.map((p) => [p.key, p.priceCents, p.bought, p.netCents]);
  it.each<[string, FanChatMediaItem[], FanChatMediaItem[], PpvHistoryItem[], (string | number | boolean | null)[][]]>([
    ["bought + locked, oldest first, free dropped",
      [media(2, 15, "2026-05-02T00:00:00Z", { isOpened: false }), media(1, 10, "2026-05-01T00:00:00Z"),
       media(3, 0, "2026-05-03T00:00:00Z")],
      [], [],
      [["m-1", 1000, true, null], ["m-2", 1500, false, null]]],
    ["purchased list counts once",
      [media(1, 10, "2026-05-01T00:00:00Z", { isOpened: false })], [media(1, 10, "2026-05-01T00:00:00Z")], [],
      [["m-1", 1000, true, null]]],
    ["ledger message_id marks bought and supplies gross and net",
      [media(1, 10, "2026-05-01T00:00:00Z", { isOpened: false })], [],
      [tx(5, 1120, "2026-05-01T01:00:00Z", { message_id: 1, net_cents: 896 })],
      [["m-1", 1120, true, 896]]],
    ["a locked item never takes a sale by price",
      [media(1, 10, "2026-05-01T00:00:00Z", { isOpened: false })], [],
      [tx(9, 1000, "2026-05-02T00:00:00Z")],
      [["m-1", 1000, false, null], ["tx-9", 1000, true, null]]],
    ["unmatched ledger sale stays a bought point",
      [media(1, 10, "2026-05-01T00:00:00Z")], [],
      [tx(8, 2500, "2026-04-01T00:00:00Z", { net_cents: 2000 })],
      [["tx-8", 2500, true, 2000], ["m-1", 1000, true, null]]],
  ])("%s", (_name, all, purchased, ledger, want) => {
    expect(view(ppvTimeline(all, purchased, ledger, 2))).toEqual(want);
  });

  it("counts media types and scales by the currency's minor digits", () => {
    const m = media(1, 1234, "2026-05-01T00:00:00Z", {
      media: [{ id: 1, type: "photo" }, { id: 2, type: "video" }, { id: 3, type: "video" }] as FanChatMediaItem["media"],
    });
    const [p, duplicate] = ppvTimeline([m], [], [tx(1, 1234, m.createdAt)], 0);
    expect(duplicate).toBeUndefined();
    expect(p.priceCents).toBe(1234);
    expect(p.counts).toEqual({ photo: 1, video: 2, audio: 0, gif: 0 });
  });
});

describe("ppvStats", () => {
  it.each<[string, PpvPoint[], number | undefined, object]>([
    ["empty", [], undefined, { all: 0, bought: 0, pct: null, maxCents: null, minCents: null }],
    ["buy rate and range",
      [pt("a", 500, "x"), pt("b", 2000, "x", false), pt("c", 1000, "x")], undefined,
      { all: 3, bought: 2, pct: 67, maxCents: 2000, minCents: 500 }],
    ["window keeps the newest",
      [pt("a", 9900, "x"), pt("b", 2000, "x", false), pt("c", 1000, "x")], 2,
      { all: 2, bought: 1, pct: 50, maxCents: 2000, minCents: 1000 }],
  ])("%s", (_name, pts, window, want) => {
    expect(ppvStats(pts, window)).toEqual(want);
  });
});

it("keeps older ledger-only sales out of the chart stats until the media window covers them", () => {
  const all = [media(1, 10, "2026-05-01T00:00:00Z", { isOpened: false })];
  const points = ppvTimeline(all, [], [tx(1, 9000, "2026-04-01T00:00:00Z", { message_id: 9 })], 2);
  expect(ppvStats(timelineWindow(points, all, true))).toMatchObject({ pct: 0, maxCents: 1000 });
  expect(ppvStats(timelineWindow(points, all, false))).toMatchObject({ pct: 50, maxCents: 9000 });
});

it("cuts off older sends from both purchase sources while creator media has more pages", () => {
  const cutoff = "2026-05-01T00:00:00Z";
  const sent = "2026-04-01T00:00:00Z";
  const purchased = "2026-05-02T00:00:00Z";
  const all = [media(1, 10, cutoff, { isOpened: false })];
  const points = ppvTimeline(all, [media(2, 20, sent)], [
    tx(1, 6000, purchased, { message_id: 3, sent_at: sent }),
  ], 2);
  expect(ppvStats(timelineWindow(points, all, true))).toMatchObject({ pct: 0, maxCents: 1000 });
  expect(ppvStats(timelineWindow(points, all, false))).toMatchObject({ pct: 67, maxCents: 6000 });
  expect(points.find((point) => point.ofMessageId === 3)).toMatchObject({ at: sent, purchasedAt: purchased });
});

describe("salesSummary", () => {
  const recent = { count: 10, bought: 2, buy_rate_pct: 20, highest_cents: 2500, lowest_cents: 750, currency: null };
  const stats = ppvStats([pt("a", 900, null)]);
  it.each([
    [true, false, false, null, null],
    [true, false, true, 100, { max: 900, min: 900 }],
    [false, false, false, 20, { max: 2500, min: 750 }],
    [true, true, true, 20, { max: 2500, min: 750 }],
  ] as const)("media=%s failed=%s settled=%s", (canMedia, mediaFailed, settled, pct, range) => {
    const summary = salesSummary({ canMedia, mediaFailed, settled, stats, recent });
    expect(summary.buyRate?.pct ?? null).toBe(pct);
    expect(summary.priceRange).toEqual(range);
  });
});

describe("chartStatus", () => {
  it.each([
    [false, false, false, false, null],
    [false, true, false, true, null],
    [false, true, true, true, "failed"],
    [true, true, true, false, "failed"],
    [true, true, false, true, "loading"],
    [true, false, false, true, "olderOnly"],
    [true, false, false, false, "none"],
  ] as const)("empty=%s loading=%s failed=%s hasOlder=%s", (empty, loading, failed, hasOlder, status) => {
    expect(chartStatus({ empty, loading, failed, hasOlder })).toBe(status);
  });
});

describe("yTicks", () => {
  it.each<[number, number[]]>([
    [0, [0]],
    [500, [0, 200, 400, 600]],
    [16900, [0, 5000, 10000, 15000, 20000]],
    [1000, [0, 500, 1000]],
  ])("%i", (max, want) => {
    expect(yTicks(max)).toEqual(want);
  });
});

describe("fmtChartDate", () => {
  it.each<[string | null, string]>([
    ["2026-09-19T12:00:00Z", "Sep 19, 2026"],
    ["2026-01-05T12:00:00", "Jan 5, 2026"],
    [null, "—"],
  ])("%s", (iso, want) => {
    expect(fmtChartDate(iso)).toBe(want);
  });
});

describe("chartGeometry", () => {
  it("fills 7 slots, scrolls past them, scales to the top tick", () => {
    const four = chartGeometry([pt("a", 0, "x"), pt("b", 800, "x"), pt("c", 0, "x"), pt("d", 0, "x")], { padTop: 20 });
    expect(four.widthPct).toBe(100);
    expect(four.points.map((p) => p.xPct)).toEqual([12.5, 37.5, 62.5, 87.5]);
    expect(four.points.slice(0, 2).map((p) => p.yPct)).toEqual([100, 20]);
    expect(four.ticks.map((t) => [t.cents, t.yPct])).toEqual([[0, 100], [200, 80], [400, 60], [600, 40], [800, 20]]);
    const fourteen = chartGeometry(Array.from({ length: 14 }, (_, i) => pt(`p${i}`, 100, "x")), { padTop: 20 });
    expect(fourteen.widthPct).toBe(200);
  });

  it("path starts at the first point", () => {
    const g = chartGeometry([pt("a", 0, "x"), pt("b", 100, "x")], { padTop: 0 });
    expect(g.path.startsWith("M25,100 C")).toBe(true);
  });
});

describe("smoothPath", () => {
  it("passes through every point without overshooting its neighbors", () => {
    const points = [{ x: 0, y: 90 }, { x: 30, y: 10 }, { x: 60, y: 90 }, { x: 90, y: 90 }];
    const [start, ...segments] = smoothPath(points).slice(1).split(" C");
    expect(start).toBe("0,90");
    expect(segments).toHaveLength(points.length - 1);
    segments.forEach((segment, i) => {
      const [a, b, end] = segment.split(" ").map((pair) => pair.split(",").map(Number));
      const { x, y } = points[i + 1];
      expect(end).toEqual([x, y]);
      for (const [, controlY] of [a, b]) {
        expect(controlY).toBeGreaterThanOrEqual(Math.min(points[i].y, y));
        expect(controlY).toBeLessThanOrEqual(Math.max(points[i].y, y));
      }
    });
    expect(smoothPath([])).toBe("");
  });
});

describe("spendKindLabel", () => {
  it.each<[string, string]>([
    ["ppv_message", "PPV"], ["tip", "Tip"], ["rebill", "Subscription"], ["gift_card", "Gift card"], ["", "—"],
  ])("%s", (kind, want) => {
    expect(spendKindLabel(kind)).toBe(want);
  });
});

describe("spendDetail", () => {
  const e = { kind: "ppv_message", cents: 16900, at: "2026-09-19T12:00:00Z" };
  it.each<[string, Parameters<typeof spendDetail>[0], "amount" | "date", string | null]>([
    ["amount", e, "amount", "PPV | $169"],
    ["date", e, "date", "PPV | Sep 19, 2026"],
    ["no kind", { kind: "", cents: null, at: "x" }, "amount", null],
    ["nothing", null, "date", null],
  ])("%s", (_name, ev, tail, want) => {
    expect(spendDetail(ev, "USD", tail)).toBe(want);
  });
});

describe("tipAvgCents", () => {
  it.each<[string, { tips_cents: number; tips_count?: number } | undefined, number | null]>([
    ["ledger tips ÷ tip count", { tips_cents: 51200, tips_count: 3 }, 17067],
    ["no tips", { tips_cents: 0, tips_count: 0 }, null],
    ["old response", { tips_cents: 100 }, null],
    ["no summary", undefined, null],
  ])("%s", (_name, s, want) => {
    expect(tipAvgCents(s)).toBe(want);
  });
});

describe("boughtChart", () => {
  it.each<[string, PpvPoint[], string[], object | null]>([
    ["drops locked PPVs and ranges only the bought", [pt("a", 2088, "2026-11-12", false), pt("b", 999, "2026-11-19"), pt("c", 3000, "2026-11-20")], ["b", "c"], { max: 3000, min: 999 }],
    ["nothing bought", [pt("a", 6999, "2026-11-25", false)], [], null],
    ["empty", [], [], null],
  ])("%s", (_name, pts, keys, range) => {
    const out = boughtChart(pts);
    expect(out.points.map((p) => p.key)).toEqual(keys);
    expect(out.range).toEqual(range);
  });
});
