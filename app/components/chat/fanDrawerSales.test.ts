import { describe, expect, it } from "vitest";

import { type FanChatMediaItem } from "@/hooks/useFanChatMedia";
import { type PpvHistoryItem } from "@/hooks/useFanPpvHistory";
import {
  buildSaleRows, chartGeometry, fmtChartDate, fmtSummDollars, formatAccounting, highestSpendOf, lastSpendOf, ppvStats,
  ppvTimeline, priceMatchScore, smoothPath, spendDetail, spendKindLabel, timelineWantsMore, tipAvgCents, totalSpendText,
  UNSOLD_MAX_PAGES, unsoldOf, yTicks, type PpvPoint,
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
  buildSaleRows(m, l).map((r) => [r.key, r.thumbs.length ? r.ofMessageId : null]);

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
    })]);
    expect(row).toEqual({
      key: "tx-7", ofMessageId: 99, text: "", priceCents: 1800, purchasedAt: "2026-05-01T10:00:00Z",
      thumbs: [], netCents: 1440, feeCents: 360, vatCents: null, employeeName: "Kay", employeeColor: "#f00", mediaId: null,
    });
  });
});

describe("unsoldOf", () => {
  const unsold = (id: number, at: string) => media(id, 10, at, { isOpened: false });
  const page = (...list: FanChatMediaItem[]) => ({ list });
  it.each<[string, { list: FanChatMediaItem[] }[] | undefined, number[], boolean]>([
    ["no pages yet: nothing, no paging", undefined, [], false],
    ["paid + unopened only, newest first, latest 2",
      [page(unsold(1, "2026-01-01T00:00:00Z"), media(2, 0, "2026-04-01T00:00:00Z", { isOpened: false }),
        media(3, 10, "2026-04-02T00:00:00Z"), unsold(4, "2026-03-01T00:00:00Z")),
       page(unsold(5, "2026-02-01T00:00:00Z"))],
      [4, 5], false],
    ["fewer than 2 found: page on", [page(unsold(1, "2026-01-01T00:00:00Z"))], [1], true],
    ["empty first page: page on", [page()], [], true],
    ["stops at UNSOLD_MAX_PAGES", Array.from({ length: UNSOLD_MAX_PAGES }, () => page()), [], false],
  ])("%s", (_name, pages, ids, wantMore) => {
    const r = unsoldOf(pages);
    expect(r.items.map((m) => m.id)).toEqual(ids);
    expect(r.wantMore).toBe(wantMore);
  });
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
    const resp = (currency: string | null, total_cents: number) => ({
      items: [], summary: { ...summary, messages_cents: 0, total_cents }, currency,
    });
    expect(totalSpendText(0, resp("EUR", 1000))).toBe("€10.00");
    expect(totalSpendText(0, resp(null, 1000))).toBe("—");
    expect(totalSpendText(4000, resp("USD", 1))).toBe("$40");
    expect(totalSpendText(0, undefined)).toBe("$0");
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
    ["ledger message_id marks bought and lends the net",
      [media(1, 10, "2026-05-01T00:00:00Z", { isOpened: false })], [],
      [tx(5, 1000, "2026-05-01T01:00:00Z", { message_id: 1, net_cents: 800 })],
      [["m-1", 1000, true, 800]]],
    ["a locked item never takes a sale by price",
      [media(1, 10, "2026-05-01T00:00:00Z", { isOpened: false })], [],
      [tx(9, 1000, "2026-05-02T00:00:00Z")],
      [["m-1", 1000, false, null], ["tx-9", 1000, true, null]]],
    ["unmatched ledger sale stays a bought point",
      [media(1, 10, "2026-05-01T00:00:00Z")], [],
      [tx(8, 2500, "2026-04-01T00:00:00Z", { net_cents: 2000 })],
      [["tx-8", 2500, true, 2000], ["m-1", 1000, true, null]]],
  ])("%s", (_name, all, purchased, ledger, want) => {
    expect(view(ppvTimeline(all, purchased, ledger))).toEqual(want);
  });

  it("counts media types and scales by the currency's minor digits", () => {
    const m = media(1, 1234, "2026-05-01T00:00:00Z", {
      media: [{ id: 1, type: "photo" }, { id: 2, type: "video" }, { id: 3, type: "video" }] as FanChatMediaItem["media"],
    });
    const [p] = ppvTimeline([m], [], [], 0);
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

describe("timelineWantsMore", () => {
  const page = (n: number, price = 10) => ({ list: Array.from({ length: n }, (_, i) => media(i, price, "x")) });
  it.each<[string, { list: FanChatMediaItem[] }[] | undefined, number, boolean]>([
    ["no pages yet", undefined, 50, false],
    ["short of the window", [page(20)], 50, true],
    ["free items don't count", [page(20, 0), page(20)], 30, true],
    ["window filled", [page(20), page(20)], 40, false],
    ["page cap", Array.from({ length: UNSOLD_MAX_PAGES }, () => page(1)), 50, false],
  ])("%s", (_name, pages, window, want) => {
    expect(timelineWantsMore(pages, window)).toBe(want);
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
  it.each<[string, { x: number; y: number }[], string]>([
    ["empty", [], ""],
    ["single point", [{ x: 10, y: 20 }], "M10,20"],
    ["flat line", [{ x: 0, y: 50 }, { x: 30, y: 50 }], "M0,50 C10,50 20,50 30,50"],
    ["peak never overshoots", [{ x: 0, y: 90 }, { x: 30, y: 10 }, { x: 60, y: 90 }],
      "M0,90 C10,63.33 20,10 30,10 C40,10 50,63.33 60,90"],
  ])("%s", (_name, pts, want) => {
    expect(smoothPath(pts)).toBe(want);
  });
});

describe("lastSpendOf", () => {
  const ledger = { kind: "tip", cents: 500, at: "2026-05-01T10:00:00Z" };
  it.each<[string, string | null, typeof ledger | null, PpvPoint[], object | null]>([
    ["nothing", null, null, [], null],
    ["ledger only", null, ledger, [], ledger],
    ["newer bought pill beats the ledger", null, ledger,
      [pt("a", 1500, "2026-05-01T09:00:00Z", true, "2026-05-02T00:00:00Z")],
      { kind: "ppv_message", cents: 1500, at: "2026-05-02T00:00:00Z" }],
    ["activity within minutes lends the ledger detail", "2026-05-01T10:03:00Z", ledger, [], ledger],
    ["newer activity without detail keeps the time", "2026-05-03T00:00:00Z", ledger, [],
      { kind: "", cents: null, at: "2026-05-03T00:00:00Z" }],
  ])("%s", (_name, activity, l, pts, want) => {
    expect(lastSpendOf(activity, l, pts)).toEqual(want);
  });
});

describe("highestSpendOf", () => {
  const ledger = { kind: "tip", cents: 5000, at: "2026-05-01T10:00:00Z" };
  it.each<[string, typeof ledger | null, PpvPoint[], object | null]>([
    ["nothing", null, [], null],
    ["ledger wins over smaller pills", ledger, [pt("a", 1000, "x")], ledger],
    ["a bigger bought pill wins; locked never counts", ledger,
      [pt("a", 9000, "2026-04-01T00:00:00Z"), pt("b", 20000, "x", false)],
      { kind: "ppv_message", cents: 9000, at: "2026-04-01T00:00:00Z" }],
  ])("%s", (_name, l, pts, want) => {
    expect(highestSpendOf(l, pts)).toEqual(want);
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
