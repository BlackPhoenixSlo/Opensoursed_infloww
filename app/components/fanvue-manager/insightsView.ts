import type { RevenueRow } from "@/lib/cellStats";
import { toCents, type ChartParams, type RefundRow, type RetentionSnapshot, type RevenueParams, type SpendingParams, type TopSpendersParams } from "@/lib/fanvueReads";
import { fmtPrice } from "@/lib/format";

import { defaultRange } from "./fanvueDays";

export const INSIGHTS_TABS = ["earnings", "subscribers", "top", "retention", "refunds"] as const;
export type InsightsTab = (typeof INSIGHTS_TABS)[number];
export type InsightsState = { tab: InsightsTab; from: string; to: string };

export type Action =
  | { type: "tab"; tab: InsightsTab }
  | { type: "range"; from: string; to: string };

const DAY = /^\d{4}-\d{2}-\d{2}$/;

const isDay = (s: string | null): s is string => {
  if (!s || !DAY.test(s)) return false;
  const d = new Date(`${s}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === s;
};

const isTab = (s: string | null): s is InsightsTab => (INSIGHTS_TABS as readonly (string | null)[]).includes(s);

export function fromSearch(search: string, today: string): InsightsState {
  const q = new URLSearchParams(search);
  const tab = q.get("tab");
  const from = q.get("from");
  const to = q.get("to");
  const range = isDay(from) && isDay(to) && from <= to ? { from, to } : defaultRange(today);
  return { tab: isTab(tab) ? tab : "earnings", ...range };
}

export function toSearch(state: InsightsState, keep = ""): string {
  const q = new URLSearchParams(keep);
  q.set("tab", state.tab);
  q.set("from", state.from);
  q.set("to", state.to);
  return q.toString();
}

export function insightsView(state: InsightsState, action: Action): InsightsState {
  switch (action.type) {
    case "tab":
      return action.tab === state.tab ? state : { ...state, tab: action.tab };
    case "range": {
      const { from, to } = action;
      if (!isDay(from) || !isDay(to) || from > to) return state;
      return from === state.from && to === state.to ? state : { ...state, from, to };
    }
  }
}

export const ARGS = {
  earningsChart: ({ from, to }: InsightsState): ChartParams => ({ start: from, end: to }),
  revenue: ({ from, to }: InsightsState): RevenueParams => ({ from, to, group_by: "kind", include_net: true }),
  subscribersChart: ({ from, to }: InsightsState): ChartParams => ({ start: from, end: to, by: "total" }),
  topSpenders: ({ from, to }: InsightsState): TopSpendersParams => ({ by: "total", start: from, end: to }),
  spending: ({ from, to }: InsightsState): SpendingParams => ({ start: from, end: to }),
};

export const usesRange = (tab: InsightsTab): boolean => tab !== "retention";

export const nextCursor = (last: { hasMore: boolean; nextCursor: string | null }): string | null =>
  (last.hasMore && last.nextCursor) || null;

const count = (n: number) => n.toLocaleString("en-US");
const dollars = (n: number | null) => fmtPrice(toCents(n));

export function retentionTiles(s: RetentionSnapshot): { label: string; value: string }[] {
  return [
    { label: "Active paid fans", value: count(s.paidActiveFansCount) },
    { label: "New paid fans", value: count(s.paidNewFansCount) },
    { label: "Churned paid fans", value: count(s.paidChurnedFansCount) },
    { label: "Churn rate", value: `${(s.paidFanChurnRate * 100).toFixed(1)}%` },
    { label: "Revenue", value: dollars(s.revenueCurrent) },
    { label: "Revenue lost", value: dollars(s.revenueLost) },
    { label: "Fan lifetime value", value: dollars(s.ltvSimple) },
  ];
}

const REFUND_KIND: Record<string, string> = { refund: "Refund", chargeback: "Chargeback" };
export const refundKind = (r: Pick<RefundRow, "source">): string => (r.source ? REFUND_KIND[r.source] ?? r.source : "—");

export type KindKey = "all" | "subscriptions" | "tips" | "messages" | "posts";

export const KIND_TILES: { key: KindKey; label: string; kinds: readonly string[] | null }[] = [
  { key: "all", label: "Total", kinds: null },
  { key: "subscriptions", label: "Subscriptions", kinds: ["subscription", "rebill"] },
  { key: "tips", label: "Tips", kinds: ["tip", "tip_post"] },
  { key: "messages", label: "Messages", kinds: ["ppv_message", "custom"] },
  { key: "posts", label: "Posts", kinds: ["ppv_post"] },
];

export const GROSS_NOTE = "Gross, before Fanvue's fee.";

export function kindTiles(rows: Pick<RevenueRow, "kind" | "total_cents" | "net_cents" | "net_missing_count">[]): { label: string; gross: number; net: number | null }[] {
  return KIND_TILES.map(({ label, kinds }) => {
    const hit = rows.filter((r) => kinds === null || (r.kind !== null && kinds.includes(r.kind)));
    const gross = hit.reduce((s, r) => s + r.total_cents, 0);
    const net = hit.every((r) => r.net_cents != null && !r.net_missing_count) ? hit.reduce((s, r) => s + (r.net_cents ?? 0), 0) : null;
    return { label, gross, net };
  });
}
