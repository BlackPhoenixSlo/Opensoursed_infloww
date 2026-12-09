import { fmtCents, money } from "@/lib/format";
import { videoSrc } from "@/lib/videoQuality";
import { stripOFHtml } from "@/lib/ofHtml";
import { type FanChatMediaItem } from "@/hooks/useFanChatMedia";
import { type FanInsights } from "@/hooks/useFanInsights";
import { type PpvHistoryItem, type PpvHistoryResp, type SpendEvent } from "@/hooks/useFanPpvHistory";

const UNSOLD_SHOWN = 2;
const UNSOLD_MAX_PAGES = 5;

export function unsoldOf(points: PpvPoint[], media: FanChatMediaItem[]): FanChatMediaItem[] {
  const byId = new Map(media.map((item) => [item.id, item]));
  return points.filter((p) => !p.bought).flatMap((p) => {
    const item = p.mediaId == null ? undefined : byId.get(p.mediaId);
    return item ? [item] : [];
  }).slice(-UNSOLD_SHOWN).reverse();
}

export function shouldPageUnsold(pageCount: number, unsoldCount: number): boolean {
  return pageCount > 0 && pageCount < UNSOLD_MAX_PAGES && unsoldCount < UNSOLD_SHOWN;
}

export interface PpvSaleThumb {
  rawUrl: string;
  rawFullUrl: string;
  rawVideoUrl: string;
  durationSec: number;
  isVideo: boolean;
}

export interface PpvSaleRowData {
  key: string;
  ofMessageId: number | null;
  text: string;
  priceCents: number;
  purchasedAt: string | null;
  thumbs: PpvSaleThumb[];
  netCents: number | null;
  feeCents: number | null;
  vatCents: number | null;
  employeeName: string | null;
  employeeColor: string | null;
  mediaId: number | null;
}

export interface LightboxMedia {
  proxiedUrl: string;
  isVideo: boolean;
}

// OF reports 0 for long-tenure/hidden accounts even with activity, so 0 counts as missing.
export function fmtSummDollars(
  ofDollars: number | null | undefined, dbCents: number | null | undefined, currency: string | null,
): string {
  if (currency !== "USD") return typeof dbCents === "number" && dbCents > 0 ? money(dbCents, currency) : "—";
  if (typeof ofDollars === "number" && ofDollars > 0) return `$${Math.round(ofDollars).toLocaleString("en-US")}`;
  if (typeof dbCents === "number" && dbCents > 0) return `$${Math.round(dbCents / 100).toLocaleString("en-US")}`;
  return "—";
}

// Relay stamps can be tz-naive UTC.
export function parseUtcMs(s: string | null): number | null {
  if (!s) return null;
  let str = s;
  if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(str) && !/(Z|[+-]\d{2}:?\d{2})$/.test(str)) {
    str = str.replace(" ", "T") + "Z";
  }
  const t = new Date(str).getTime();
  return Number.isNaN(t) ? null : t;
}

export function fmtFullDateTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const datePart = d.toLocaleDateString(undefined, {
    month: "short", day: "numeric", year: "numeric",
  });
  const timePart = d.toLocaleTimeString(undefined, {
    hour: "numeric", minute: "2-digit",
  });
  return `${datePart} at ${timePart}`;
}

export function totalSpendText(
  storedCents: number, summary: PpvHistoryResp["summary"] | undefined, currency: string | null,
): string {
  if (!summary) return "—";
  if (currency === "USD") return storedCents ? fmtCents(storedCents) : "$0";
  return money(summary.total_cents, currency);
}

export function formatAccounting(row: PpvSaleRowData, currency: string | null): string | null {
  if (!currency) return null;
  const parts: string[] = [];
  if (row.netCents != null) parts.push(`net ${money(row.netCents, currency)}`);
  if (row.feeCents != null) parts.push(`fee ${money(row.feeCents, currency)}`);
  if (row.vatCents != null && row.vatCents !== 0) parts.push(`VAT ${money(row.vatCents, currency)}`);
  return parts.length ? parts.join(" · ") : null;
}

export function pickThumbs(media: FanChatMediaItem["media"]): PpvSaleThumb[] {
  if (!media) return [];
  return media.map((m) => {
    const f = m.files ?? {};
    const thumbUrl =
      f.squarePreview?.url ?? f.thumb?.url ?? f.preview?.url ?? f.full?.url ?? "";
    const fullUrl =
      f.full?.url ?? f.preview?.url ?? f.squarePreview?.url ?? f.thumb?.url ?? "";
    const isVideo = m.type === "video";
    const videoUrl = isVideo ? videoSrc(m, "low") : "";
    return {
      rawUrl: thumbUrl ?? "",
      rawFullUrl: fullUrl ?? "",
      rawVideoUrl: videoUrl ?? "",
      durationSec: typeof m.duration === "number" ? m.duration : 0,
      isVideo,
    };
  });
}

// OF list price vs ledger gross: VAT (~12% EU), FX rounding; strict candidates +-2c, loose +-10%.
export function priceMatchScore(ofCents: number, it: PpvHistoryItem): "strict" | "loose" | null {
  const lc = it.price_cents;
  const candidates: number[] = [lc];
  if (it.vat_cents) {
    candidates.push(lc - it.vat_cents);
    candidates.push(lc + it.vat_cents);
  }
  if (it.net_cents != null && it.fee_cents != null) {
    candidates.push(it.net_cents + it.fee_cents);
  }
  for (const c of candidates) {
    if (Math.abs(ofCents - c) <= 2) return "strict";
  }
  if (lc > 0 && Math.abs(ofCents - lc) / lc < 0.10) return "loose";
  return null;
}

export const ofPriceMinor = (price: number | null | undefined, digits: number): number =>
  Math.round((price ?? 0) * 10 ** digits);

// Ledger is the spine; each OF item is consumed at most once so same-priced rows cannot share one.
export function buildSaleRows(
  media: FanChatMediaItem[],
  ledger: PpvHistoryItem[],
  digits: number,
): PpvSaleRowData[] {
  const sortedLedger = [...ledger].sort(
    (a, b) =>
      +new Date(b.purchased_at ?? b.sent_at ?? 0) -
      +new Date(a.purchased_at ?? a.sent_at ?? 0),
  );
  const mediaById = new Map(media.map((m) => [m.id, m] as const));
  const usedMediaIds = new Set<number>();

  const directMatches = new Map<number, FanChatMediaItem>();
  for (const it of sortedLedger) {
    const direct = it.message_id == null ? undefined : mediaById.get(it.message_id);
    if (!direct || usedMediaIds.has(direct.id)) continue;
    directMatches.set(it.transaction_id, direct);
    usedMediaIds.add(direct.id);
  }

  function chooseMedia(it: PpvHistoryItem): FanChatMediaItem | null {
    if (it.message_id != null) return directMatches.get(it.transaction_id) ?? null;
    const ts = +new Date(it.purchased_at ?? it.sent_at ?? 0);
    let bestStrict: FanChatMediaItem | null = null;
    let bestStrictDelta = Number.POSITIVE_INFINITY;
    let bestLoose: FanChatMediaItem | null = null;
    let bestLooseDelta = Number.POSITIVE_INFINITY;
    for (const m of media) {
      if (usedMediaIds.has(m.id)) continue;
      const ofCents = ofPriceMinor(m.price, digits);
      const score = priceMatchScore(ofCents, it);
      if (!score) continue;
      const mTs = +new Date(m.createdAt);
      const delta = ts && mTs ? Math.abs(mTs - ts) : Number.POSITIVE_INFINITY;
      if (score === "strict") {
        if (delta < bestStrictDelta) { bestStrictDelta = delta; bestStrict = m; }
      } else if (delta < bestLooseDelta) {
        bestLooseDelta = delta; bestLoose = m;
      }
    }
    return bestStrict ?? bestLoose;
  }

  return sortedLedger.map((it) => {
    const best = chooseMedia(it);
    if (best) usedMediaIds.add(best.id);
    return {
      key: `tx-${it.transaction_id}`,
      ofMessageId: best?.id ?? it.message_id,
      text: best ? stripOFHtml(best.text) : "",
      priceCents: it.price_cents,
      purchasedAt: it.purchased_at ?? it.sent_at,
      thumbs: best ? pickThumbs(best.media) : [],
      netCents: it.net_cents,
      feeCents: it.fee_cents,
      vatCents: it.vat_cents,
      employeeName: it.employee_name,
      employeeColor: it.employee_color,
      mediaId: best?.id ?? null,
    };
  });
}

export const PPV_WINDOW = 50;
export const PPV_LEDGER_MAX = 200;

export function ledgerHasMore(items: PpvHistoryItem[] | undefined, limit: number): boolean {
  return limit < PPV_LEDGER_MAX && (items?.length ?? 0) >= limit;
}
export const PPV_PER_PAGE = 7;

export interface MediaCounts { photo: number; video: number; audio: number; gif: number }

export interface PpvPoint extends PpvSaleRowData {
  at: string | null;
  bought: boolean;
  counts: MediaCounts;
}

function countsOf(media: FanChatMediaItem["media"] | undefined): MediaCounts {
  const c = { photo: 0, video: 0, audio: 0, gif: 0 };
  for (const m of media ?? []) {
    if (m.type === "video") c.video++;
    else if (m.type === "audio") c.audio++;
    else if (m.type === "gif") c.gif++;
    else c.photo++;
  }
  return c;
}

const NO_COUNTS: MediaCounts = { photo: 0, video: 0, audio: 0, gif: 0 };
const timeOf = (p: { at: string | null }) => parseUtcMs(p.at) ?? 0;

export function ppvTimeline(
  allMedia: FanChatMediaItem[], purchasedMedia: FanChatMediaItem[], ledger: PpvHistoryItem[], digits: number,
): PpvPoint[] {
  const byId = new Map<number, FanChatMediaItem>();
  for (const m of [...purchasedMedia, ...allMedia]) {
    if ((m.price ?? 0) > 0 && !byId.has(m.id)) byId.set(m.id, m);
  }
  const purchasedIds = new Set(purchasedMedia.map((m) => m.id));
  const ledgerIds = new Set(ledger.map((t) => t.message_id));
  const isBought = (m: FanChatMediaItem) => m.isOpened === true || purchasedIds.has(m.id) || ledgerIds.has(m.id);
  const sales = buildSaleRows([...byId.values()].filter(isBought), ledger, digits);
  const saleByMedia = new Map(sales.flatMap((r) => (r.mediaId == null ? [] : [[r.mediaId, r] as const])));

  const points: PpvPoint[] = [...byId.values()].map((m) => {
    const sale = saleByMedia.get(m.id);
    return {
      key: `m-${m.id}`,
      ofMessageId: m.id,
      mediaId: m.id,
      text: stripOFHtml(m.text),
      priceCents: sale?.priceCents ?? ofPriceMinor(m.price, digits),
      at: m.createdAt,
      purchasedAt: sale?.purchasedAt ?? null,
      bought: isBought(m),
      thumbs: pickThumbs(m.media),
      counts: countsOf(m.media),
      netCents: sale?.netCents ?? null,
      feeCents: sale?.feeCents ?? null,
      vatCents: sale?.vatCents ?? null,
      employeeName: sale?.employeeName ?? null,
      employeeColor: sale?.employeeColor ?? null,
    };
  });
  const sentBySale = new Map(ledger.map((item) => [`tx-${item.transaction_id}`, item.sent_at]));
  for (const r of sales) {
    if (r.mediaId == null) points.push({ ...r, at: sentBySale.get(r.key) ?? r.purchasedAt, bought: true, counts: NO_COUNTS });
  }
  return points.sort((a, b) => timeOf(a) - timeOf(b));
}

export interface PpvStats { all: number; bought: number; pct: number | null; maxCents: number | null; minCents: number | null }

export function ppvStats(points: PpvPoint[], window = PPV_WINDOW): PpvStats {
  const recent = points.slice(-window);
  const prices = recent.map((p) => p.priceCents);
  const bought = recent.filter((p) => p.bought).length;
  return {
    all: recent.length,
    bought,
    pct: recent.length ? Math.round((bought * 100) / recent.length) : null,
    maxCents: prices.length ? Math.max(...prices) : null,
    minCents: prices.length ? Math.min(...prices) : null,
  };
}

export function timelineWindow(points: PpvPoint[], allMedia: FanChatMediaItem[], hasOlder: boolean): PpvPoint[] {
  if (!hasOlder) return points;
  const oldest = allMedia.reduce((at, item) => Math.min(at, parseUtcMs(item.createdAt) ?? Infinity), Infinity);
  return points.filter((p) => timeOf(p) >= oldest);
}

export interface PriceRange { max: number; min: number }

export function boughtChart(points: PpvPoint[]): { points: PpvPoint[]; range: PriceRange | null } {
  const bought = points.filter((p) => p.bought);
  const prices = bought.map((p) => p.priceCents);
  return { points: bought, range: prices.length ? { max: Math.max(...prices), min: Math.min(...prices) } : null };
}

export function salesSummary({ canMedia, mediaFailed, settled, stats, recent }: {
  canMedia: boolean;
  mediaFailed: boolean;
  settled: boolean;
  stats: PpvStats;
  recent: FanInsights["ppv_recent"] | undefined;
}): { buyRate: { bought: number; all: number; pct: number } | null; priceRange: PriceRange | null } {
  if (!canMedia || mediaFailed) {
    return {
      buyRate: recent?.buy_rate_pct != null ? { bought: recent.bought, all: recent.count, pct: recent.buy_rate_pct } : null,
      priceRange: recent?.highest_cents != null && recent.lowest_cents != null
        ? { max: recent.highest_cents, min: recent.lowest_cents }
        : null,
    };
  }
  if (!settled) return { buyRate: null, priceRange: null };
  return {
    buyRate: stats.pct == null ? null : { bought: stats.bought, all: stats.all, pct: stats.pct },
    priceRange: stats.maxCents == null || stats.minCents == null ? null : { max: stats.maxCents, min: stats.minCents },
  };
}

export function chartStatus({ empty, loading, failed, hasOlder }: {
  empty: boolean;
  loading: boolean;
  failed: boolean;
  hasOlder: boolean;
}): "failed" | "loading" | "olderOnly" | "none" | null {
  if (failed) return "failed";
  if (!empty) return null;
  if (loading) return "loading";
  return hasOlder ? "olderOnly" : "none";
}

export function fmtChartDate(iso: string | null): string {
  const t = parseUtcMs(iso);
  if (t == null) return "—";
  return new Date(t).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

function niceStep(raw: number): number {
  const mag = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / mag;
  return (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
}

export function yTicks(maxCents: number, count = 4): number[] {
  if (maxCents <= 0) return [0];
  const step = niceStep(maxCents / count);
  const top = Math.ceil(maxCents / step) * step;
  return Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step);
}

export function smoothPath(pts: { x: number; y: number }[]): string {
  const f = (n: number) => +n.toFixed(2);
  if (pts.length === 0) return "";
  if (pts.length === 1) return `M${f(pts[0].x)},${f(pts[0].y)}`;
  const d = pts.slice(1).map((p, i) => (p.y - pts[i].y) / (p.x - pts[i].x));
  const m = pts.map((_, i) => {
    if (i === 0) return d[0];
    if (i === pts.length - 1) return d[i - 1];
    return d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2;
  });
  d.forEach((di, i) => {
    if (di === 0) { m[i] = 0; m[i + 1] = 0; return; }
    const a = m[i] / di, b = m[i + 1] / di, h = a * a + b * b;
    if (h > 9) { const t = 3 / Math.sqrt(h); m[i] = t * a * di; m[i + 1] = t * b * di; }
  });
  let out = `M${f(pts[0].x)},${f(pts[0].y)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const h = (pts[i + 1].x - pts[i].x) / 3;
    out += ` C${f(pts[i].x + h)},${f(pts[i].y + m[i] * h)} ${f(pts[i + 1].x - h)},${f(pts[i + 1].y - m[i + 1] * h)} ${f(pts[i + 1].x)},${f(pts[i + 1].y)}`;
  }
  return out;
}

export interface ChartGeometry {
  widthPct: number;
  slotPct: number;
  points: { xPct: number; yPct: number }[];
  ticks: { cents: number; yPct: number }[];
  path: string;
}

export function chartGeometry(
  points: PpvPoint[], { perPage = PPV_PER_PAGE, padTop }: { perPage?: number; padTop: number },
): ChartGeometry {
  const n = points.length;
  const ticksCents = yTicks(Math.max(0, ...points.map((p) => p.priceCents)));
  const top = ticksCents[ticksCents.length - 1] || 1;
  const yPct = (c: number) => padTop + (1 - c / top) * (100 - padTop);
  const xy = points.map((p, i) => ({ xPct: ((i + 0.5) / n) * 100, yPct: yPct(p.priceCents) }));
  return {
    widthPct: (Math.max(n, perPage) / perPage) * 100,
    slotPct: n ? 100 / n : 100,
    points: xy,
    ticks: ticksCents.map((cents) => ({ cents, yPct: yPct(cents) })),
    path: smoothPath(xy.map((p) => ({ x: p.xPct, y: p.yPct }))),
  };
}

const KIND_LABEL: Record<string, string> = {
  ppv_message: "PPV", ppv: "PPV", ppv_post: "Post", ppv_stream: "Stream", post: "Post",
  tip: "Tip", tip_post: "Tip", tip_stream: "Tip", subscription: "Subscription", rebill: "Subscription", custom: "Custom",
};

export const spendKindLabel = (kind: string): string =>
  KIND_LABEL[kind] ?? (kind ? kind[0].toUpperCase() + kind.slice(1).replace(/_/g, " ") : "—");

export function spendDetail(e: SpendEvent | null, currency: string | null, tail: "amount" | "date"): string | null {
  if (!e?.kind) return null;
  const end = tail === "amount" ? (e.cents == null || currency == null ? null : money(e.cents, currency)) : (e.at ? fmtChartDate(e.at) : null);
  return end ? `${spendKindLabel(e.kind)} | ${end}` : spendKindLabel(e.kind);
}

export function tipAvgCents(summary: { tips_cents: number; tips_count?: number } | undefined): number | null {
  return summary?.tips_count ? Math.round(summary.tips_cents / summary.tips_count) : null;
}
