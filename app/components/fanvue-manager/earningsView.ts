import type { RevenueRow } from "@/lib/cellStats";
import type {
  ChartParams, EarningsChartResp, EarningsSeriesKey, IngestHealthResp, PayoutStatsKey, PayoutStatsParams, PayoutStatsResp, RevenueParams,
  RevenueResp,
} from "@/lib/fanvueReads";

import { defaultRange } from "./fanvueDays";
import { fanvueListView, rangeRefusal, type ListAction, type ListView } from "./fanvueListView";
import { KIND_TILES, type KindKey } from "./insightsView";

export const EARN_SOURCES = [
  { value: "all", label: "All", series: "total", stats: "all" },
  { value: "subscriptions", label: "Subscriptions", series: "subscribes", stats: "subscribes" },
  { value: "tips", label: "Tips", series: "tips", stats: "tips" },
  { value: "messages", label: "Messages", series: "chat_messages", stats: "chat_messages" },
  { value: "posts", label: "Posts", series: "post", stats: "post" },
] as const satisfies readonly { value: KindKey; label: string; series: EarningsSeriesKey; stats: PayoutStatsKey }[];
export type EarnSource = KindKey;
type SourceRow = (typeof EARN_SOURCES)[number];
export const sourceOf = (v: EarnSource): SourceRow => EARN_SOURCES.find((s) => s.value === v)!;

export type EarningsView = ListView<null, EarnSource, "newest">;

export const earningsInitial = (today: string): EarningsView =>
  ({ tab: null, filter: "all", search: "", sort: "newest", range: defaultRange(today), cursor: null });

export const earningsView = (s: EarningsView, a: ListAction<EarningsView>): EarningsView => fanvueListView(s, a);

export type EarningsQuery = { revenue: RevenueParams; payoutStats: PayoutStatsParams; earningsChart: ChartParams };

export function buildEarningsQuery(v: EarningsView): EarningsQuery | null {
  if (!v.range || rangeRefusal(v.range)) return null;
  const { from, to } = v.range;
  return {
    revenue: { from, to, group_by: "kind", include_net: true },
    payoutStats: { startDate: from, endDate: to },
    earningsChart: { start: from, end: to },
  };
}

export const chartPoints = (d: EarningsChartResp | undefined, v: EarnSource) => d?.[sourceOf(v).series]?.chartAmount ?? [];

export type StatementMonth = { month: string; gross: number | null; net: number | null };
export type Statement = { gross: number | null; net: number | null; months: StatementMonth[] };

const cents = (n: number | null | undefined) => (n == null ? null : Math.round(n * 100));

export function statementOf(d: PayoutStatsResp, v: EarnSource): Statement {
  const sum = d.list.total?.[sourceOf(v).stats];
  const months = Object.entries(d.list.months ?? {})
    .map(([ts, m]) => ({ month: new Date(Number(ts) * 1000).toISOString().slice(0, 7), gross: cents(m?.total_gross), net: cents(m?.total_net) }))
    .sort((a, b) => b.month.localeCompare(a.month));
  return { gross: cents(sum?.total_gross), net: cents(sum?.total_net), months };
}

export const TIMEFRAMES = [
  { value: "7d", label: "7 days", days: 7 },
  { value: "30d", label: "30 days", days: 30 },
  { value: "90d", label: "90 days", days: 90 },
  { value: "365d", label: "12 months", days: 365 },
] as const;
export type Timeframe = (typeof TIMEFRAMES)[number]["value"];

export type EarningsListView = ListView<Timeframe, EarnSource, "newest">;

export const LIST_PAGE = 20;

export const EARNINGS_LIST_INITIAL: EarningsListView = { tab: "30d", filter: "all", search: "", sort: "newest", range: null, cursor: null };

export const earningsListView = (s: EarningsListView, a: ListAction<EarningsListView>): EarningsListView => fanvueListView(s, a);

export function buildEarningsListQuery(v: EarningsListView, today: string): RevenueParams {
  const days = TIMEFRAMES.find((t) => t.value === v.tab)!.days;
  return { ...defaultRange(today, days), group_by: "day", by_kind: true, include_net: true };
}

export type EarningRow = { day: string | null; kind: string | null; total_cents: number; count: number; net_cents: number | null };

export const netOf = (r: RevenueRow): number | null => (r.net_cents == null || r.net_missing_count ? null : r.net_cents);

export const earningRows = (d: RevenueResp): EarningRow[] =>
  d.rows.flatMap((r) => (r.by_kind ?? []).map((k) =>
    ({ day: r.day ?? null, kind: k.kind, total_cents: k.total_cents, count: k.count, net_cents: netOf(k) })));

const kindsOf = (v: EarnSource) => KIND_TILES.find((t) => t.key === v)!.kinds;

export const kindLabel = (kind: string | null): string =>
  KIND_TILES.find((t) => kind !== null && t.kinds?.includes(kind))?.label ?? "Other";

export function selectEarnings(rows: EarningRow[], v: EarningsListView): { shown: EarningRow[]; total: number } {
  const kinds = kindsOf(v.filter);
  const hit = rows
    .filter((r) => kinds === null || (r.kind !== null && kinds.includes(r.kind)))
    .sort((a, b) => (b.day ?? "").localeCompare(a.day ?? "") || b.total_cents - a.total_cents);
  return { shown: hit.slice(0, v.cursor ?? LIST_PAGE), total: hit.length };
}

export const earningsMore = (shown: number): ListAction<EarningsListView> => ({ type: "more", cursor: shown + LIST_PAGE });

const utcMs = (iso: string) => Date.parse(/(Z|[+-]\d\d:\d\d)$/.test(iso) ? iso : `${iso}Z`);

export function syncPausedLine(h: IngestHealthResp | undefined, accountId: string | null, now = Date.now()): string | null {
  const row = h?.accounts.find((a) => a.account_id === accountId);
  if (row?.current_status !== "paused") return null;
  const mins = row.paused_until ? Math.ceil((utcMs(row.paused_until) - now) / 60_000) : NaN;
  return mins > 0 ? `Fanvue sales sync is paused. Retrying in ${mins} min.` : "Fanvue sales sync is paused. Retrying soon.";
}
