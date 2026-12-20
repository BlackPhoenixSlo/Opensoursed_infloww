"use client";


import { useState } from "react";

import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { Gran } from "@/components/stats/chart";
import { ssePoll } from "@/lib/events";
import { ofProfileQuery } from "@/hooks/useAccountAvatar";
import { cellMode } from "@/lib/cellFlag";
import { mergeChattingSeries, mergeChattingStats, mergeCoverage, mergeIngestHealth, mergeRecent, mergeSalesAttr } from "@/lib/cellMerges";
import { acrossCellsPartial, type CellPartial, mergePerEmployee, mergePerModel, oneOrAcrossCellsPartial } from "@/lib/cellStats";
import { abortable, CELL_FANOUT_TIMEOUT_MS, cellFault, cellIsDown, cellTimeoutSignal, controlCell, loadCellMap } from "@/lib/cellMap";
import { groupByCell } from "@/lib/cellInbox";
import { boxOutcomes, mergeCellAnswers, reconcileAsked, windowPosts, type CellOutcome, type SalesWindow } from "@/lib/clockReassign";
import { relay, type RelayContext } from "@/lib/relay";
import type { Subtotal } from "@/lib/format";
import { REFRESH_KEYS } from "@/lib/screenBundle";
import { type FanId } from "@/lib/fanId";
import { can, type AccountPlatform } from "@/lib/platform";

const CACHE = {
  // Short so a chatter's fresh sale shows on next focus.
  staleTime: 30_000,
  gcTime: 5 * 60_000,
  refetchOnWindowFocus: true as const,
  refetchOnMount: "always" as const,
  placeholderData: keepPreviousData,
};

const BG_CTX: RelayContext = { priority: "background" };

function dateParams(from: string | null, to: string | null): string {
  const qs = new URLSearchParams();
  if (from) qs.set("from", from);
  if (to) qs.set("to", to);
  const s = qs.toString();
  return s ? `?${s}` : "";
}


export interface CoverageAccountRow {
  account_id: string;
  display_name: string | null;
  outbound_total: number;
  attributed_count: number;
  attributed_to_human: number;
  attributed_to_automation: number;
  unattributed_count: number;
  coverage_pct: number;
}

export interface CoverageResp extends CellPartial {
  from: string | null;
  to: string | null;
  automation_employee_present: boolean;
  per_account: CoverageAccountRow[];
  totals: { outbound_total: number; coverage_pct: number };
}

export function useAttributionCoverage(
  from: string | null,
  to: string | null,
  accountId?: string | null,
) {
  return useQuery<CoverageResp>({
    queryKey: ["stats", "coverage", from, to, accountId ?? null],
    queryFn: () => {
      const qs = new URLSearchParams();
      if (from) qs.set("from", from);
      if (to) qs.set("to", to);
      if (accountId) qs.set("account_id", accountId);
      const s = qs.toString();
      const path = `/admin/stats/attribution-coverage${s ? `?${s}` : ""}`;
      return oneOrAcrossCellsPartial<CoverageResp>(path, accountId, mergeCoverage, BG_CTX);
    },
    ...CACHE,
  });
}


export interface PerEmployeeRevenueByKind {
  ppv: number;
  tip: number;
}

export interface PerEmployeeAccountRow {
  account_id: string | null;
  account_nickname: string | null;
  messages_sent: number;
  ppv_conversions: number;
  revenue_cents: number;
  revenue_by_kind: PerEmployeeRevenueByKind;
  subtotals?: Subtotal[];
}

export interface PerEmployeeRow {
  employee_id: number | null;
  display_name: string | null;
  messages_sent: number;
  ppv_conversions: number;
  revenue_cents: number;
  revenue_by_kind: PerEmployeeRevenueByKind;
  per_account?: PerEmployeeAccountRow[];
  subtotals?: Subtotal[];
}

export interface EmployeeSalesPoint {
  start: string; revenue_cents: number; messages_cents: number; tips_cents: number;
}

export interface PerEmployeeResp extends CellPartial {
  employees: PerEmployeeRow[];
  attribution_fallback: string | null;
  subtotals?: Subtotal[];
}

export interface EmployeeSalesResp extends PerEmployeeResp {
  series: EmployeeSalesPoint[];
}

const ZERO_KIND: PerEmployeeRevenueByKind = { ppv: 0, tip: 0 };

export function usePerEmployee(
  from: string | null,
  to: string | null,
  byAccount: boolean = true,
  chatterOnly: boolean = false,
) {
  return useQuery<PerEmployeeResp>({
    queryKey: ["stats", "per-employee", from, to, byAccount, chatterOnly],
    queryFn: () => {
      const qs = new URLSearchParams();
      if (from) qs.set("from", from);
      if (to) qs.set("to", to);
      if (byAccount) qs.set("by_account", "true");
      if (chatterOnly) qs.set("chatter_only", "true");
      return acrossCellsPartial<PerEmployeeResp>(
        `/admin/stats/per-employee?${qs.toString()}`,
        mergePerEmployee,
        BG_CTX,
      );
    },
    select: (data) => ({
      attribution_fallback: data.attribution_fallback ?? null,
      ...(data.failedCells ? { failedCells: data.failedCells } : {}),
      employees: (data.employees ?? []).map((r) => ({
        ...r,
        revenue_by_kind: r.revenue_by_kind ?? ZERO_KIND,
        per_account: r.per_account?.map((sub) => ({
          ...sub,
          revenue_by_kind: sub.revenue_by_kind ?? ZERO_KIND,
        })),
      })),
    }),
    ...CACHE,
  });
}


export interface ChattingStatsRow {
  employee_id: number;
  display_name: string | null;
  per_account: { account_id: string; account_nickname: string | null }[];
  subtotals?: Subtotal[];
  sales_cents: number;
  ppv_sales_cents: number;
  tip_sales_cents: number;
  direct_message_sales_cents: number;
  mass_message_sales_cents: number;
  priority_mass_message_sales_cents: number;
  direct_messages_sent: number;
  direct_ppvs_sent: number;
  golden_ratio: number | null;
  ppvs_unlocked: number;
  unlock_rate: number | null;
  fans_chatted: number;
  fans_who_spent: number;
  fan_cvr: number | null;
  avg_spend_per_fan_cents: number | null;
  character_count: number;
  replies: number;
  avg_reply_seconds: number | null;
  clocked_minutes: number | null;
  sales_per_clocked_hour_cents: number | null;
  messages_per_clocked_hour: number | null;
  fans_chatted_per_clocked_hour: number | null;
}

export interface ChattingStatsResp extends CellPartial {
  employees: ChattingStatsRow[];
  attribution_fallback: string | null;
  chatter_ids: number[] | null;
  subtotals?: Subtotal[];
  clocked?: "ratesPartial" | "missing";
}

type ControlClock = { ok: true; clocked: Record<string, number> | null } | { ok: false };

async function controlClocked(path: string, control: string | null): Promise<ControlClock> {
  if (!control) return { ok: false };
  const t = cellTimeoutSignal(undefined, CELL_FANOUT_TIMEOUT_MS);
  try {
    const r = await abortable(relay.get<{ clocked?: Record<string, number> | null }>(
      `${path}${path.includes("?") ? "&" : "?"}clocked_only=true`, { ...BG_CTX, cellId: control }, t.signal), t.signal);
    return { ok: true, clocked: r.clocked ?? null };
  } catch (e) {
    if (t.timedOut() || cellIsDown(e) || cellFault(e)) return { ok: false };
    throw e;
  } finally {
    t.clear();
  }
}

export async function readChattingStats(path: string): Promise<ChattingStatsResp> {
  if (!cellMode()) return relay.get<ChattingStatsResp>(path, BG_CTX);
  const control = await controlCell();
  const clockP = controlClocked(path, control);
  const [data, clock] = await Promise.all([acrossCellsPartial<ChattingStatsResp>(path, async (p) => {
    const c = await clockP;
    return mergeChattingStats(p, c.ok ? c.clocked : null);
  }, BG_CTX), clockP]);
  const dataFailed = data.failedCells ?? [];
  const failed = clock.ok ? dataFailed : [...dataFailed, control ?? "Control"];
  return {
    ...data,
    ...(failed.length ? { failedCells: failed } : {}),
    ...(!clock.ok ? { clocked: "missing" as const } : clock.clocked && dataFailed.length ? { clocked: "ratesPartial" as const } : {}),
  };
}

export function useChattingStats(from: string | null, to: string | null, chatterOnly: boolean = false,
  enabled: boolean = true) {
  return useQuery<ChattingStatsResp>({
    queryKey: ["stats", "chatting-stats", from, to, chatterOnly],
    queryFn: () => {
      const qs = dateParams(from, to);
      const only = chatterOnly ? `${qs ? "&" : "?"}chatter_only=true` : "";
      return readChattingStats(`/admin/stats/chatting-stats${qs}${only}`);
    },
    enabled,
    ...CACHE,
  });
}

export interface ChattingSeriesFigures {
  sales_cents: number;
  direct_messages_sent: number;
  direct_ppvs_sent: number;
  ppvs_unlocked: number;
  fans_chatted: number;
}

export interface ChattingSeriesPoint extends ChattingSeriesFigures {
  start: string;
}

export interface ChattingSeriesResp extends CellPartial {
  bucket: Gran;
  series: ChattingSeriesPoint[];
  by_employee: Record<string, ChattingSeriesFigures[]>;
  attribution_fallback: string | null;
  subtotals?: Subtotal[];
}

export function useChattingSeries(from: string | null, to: string | null, bucket: Gran, chatterOnly: boolean = false) {
  const qs = new URLSearchParams(dateParams(from, to).replace(/^\?/, ""));
  qs.set("bucket", bucket);
  if (chatterOnly) qs.set("chatter_only", "true");
  return useQuery<ChattingSeriesResp>({
    queryKey: ["stats", "chatting-series", from, to, bucket, chatterOnly],
    queryFn: () => acrossCellsPartial<ChattingSeriesResp>(`/admin/stats/chatting-stats?${qs}`,
      (parts) => mergeChattingSeries(parts, bucket), BG_CTX),
    ...CACHE,
  });
}


export interface PerModelRevenueByKind {
  ppv: number;
  post: number;
  tip: number;
  subscription: number;
  rebill: number;
  custom: number;
}

export interface ModelCardSnapshotData {
  profile: OfProfile | null;
  active_fans: number | null;
  new_fans: number | null;
  profile_at: string | null;
  active_at: string | null;
  new_fans_at: string | null;
  coverage: "complete" | "missing" | "unsupported";
  refreshing: boolean;
}

export interface NewSubsWindow {
  of_subs: number; source: "of_chart" | "ws"; seen: number; deleted: number; new_fans: number; returning: number;
  spent: number; usd: number | null; partial: boolean;
}
export type NssKey = "24h" | "48h" | "7d" | "30d";
export type NewSubsSpent = { covered_since: string | null } & Record<NssKey, NewSubsWindow | null>;

export interface PerModelRow {
  account_id: string;
  display_name: string | null;
  currency: string | null;
  revenue_by_kind: PerModelRevenueByKind;
  // Same buckets over rows not yet 'cleared' (OF still settling); pending sales stay in totals.
  pending_by_kind: PerModelRevenueByKind;
  total_revenue_cents: number;
  total_net_revenue_cents: number;
  net_revenue_by_kind?: PerModelRevenueByKind;
  other_by_kind?: Partial<PerModelRevenueByKind>;
  net_other_by_kind?: Partial<PerModelRevenueByKind>;
  net_missing_count: number;
  pending_revenue_cents: number;
  pending_clears_by: string | null;
  refunded_cents?: number;
  refunded_net_cents?: number;
  messages_sent: number;
  ppvs_sent?: number;
  fans_chatted?: number;
  avg_reply_seconds?: number | null;
  ppv_conversions: number;
  new_subs_count: number;
  active_subs_count: number | null;
  ltv_cents: number | null;
  arpu_cents: number | null;
  spenders_count: number;
  of_active_fans?: number | null;
  new_subs_spent?: NewSubsSpent;
  avg_spend_per_spender_cents: number | null;
  avg_spend_per_transaction_cents: number | null;
  of_visitors: number | null;
  of_renewals: number | null;
  of_new_sub_conversion_pct: number | null;
  of_renew_on: number | null;
  of_renew_on_pct: number | null;
  card?: ModelCardSnapshotData;
}

export interface PerModelResp extends CellPartial {
  from: string | null;
  to: string | null;
  active_subs_source: "subscription_expires_at" | "unavailable" | string;
  per_model: PerModelRow[];
}

const ZERO_MODEL_KIND: PerModelRevenueByKind = {
  ppv: 0, post: 0, tip: 0, subscription: 0, rebill: 0, custom: 0,
};

function perModelUrl(from: string | null, to: string | null, { engagement = false, cards = false, refresh = false } = {}) {
  const qs = dateParams(from, to);
  const parts: string[] = [];
  if (engagement) parts.push("engagement=true");
  if (cards) parts.push("cards=true");
  if (refresh) parts.push("refresh=true");
  const extra = parts.length ? `${qs ? "&" : "?"}${parts.join("&")}` : "";
  return `/admin/stats/per-model${qs}${extra}`;
}

export function fetchPerModelCardsRefresh(from: string | null, to: string | null): Promise<PerModelResp> {
  return acrossCellsPartial<PerModelResp>(perModelUrl(from, to, { cards: true, refresh: true }), mergePerModel, BG_CTX);
}

export const perModelKey = (from: string | null, to: string | null, { engagement = false, cards = false } = {}) =>
  cards ? ["stats", "per-model", from, to, engagement, "cards"] : ["stats", "per-model", from, to, engagement];

export function usePerModel(
  from: string | null, to: string | null,
  { engagement = false, cards = false, enabled = true }: { engagement?: boolean; cards?: boolean; enabled?: boolean } = {},
) {
  return useQuery<PerModelResp>({
    queryKey: perModelKey(from, to, { engagement, cards }),
    enabled,
    queryFn: () => acrossCellsPartial<PerModelResp>(perModelUrl(from, to, { engagement, cards }), mergePerModel, BG_CTX),
    select: (data) => ({
      ...data,
      per_model: (data.per_model ?? []).map((m) => ({
        ...m,
        revenue_by_kind: m.revenue_by_kind ?? ZERO_MODEL_KIND,
        pending_by_kind: m.pending_by_kind ?? ZERO_MODEL_KIND,
      })),
    }),
    ...CACHE,
  });
}


export interface UnattributedRecentRow {
  account_id: string;
  fan_id: FanId | null;
  message_id: number | null;
  created_at: string | null;
  body: string;
  media_count: number;
}

export interface UnattributedRecentResp extends CellPartial {
  messages: UnattributedRecentRow[];
}

export function useUnattributedRecent(limit: number = 20, enabled: boolean = false) {
  return useQuery<UnattributedRecentResp>({
    queryKey: ["stats", "unattributed-recent", limit],
    enabled,
    queryFn: () =>
      acrossCellsPartial<UnattributedRecentResp>(
        `/admin/stats/attribution-coverage/recent?limit=${limit}`,
        (parts) => mergeRecent(parts, limit),
        BG_CTX,
      ),
    ...CACHE,
  });
}


export interface AutomationRunRow {
  id: number;
  account_id: string | null;
  kind: string;
  started_at: string | null;
  completed_at: string | null;
  status: string;
  stats_json: string | null;
  error_text: string | null;
}

export interface AutomationRunsResp {
  runs: AutomationRunRow[];
}

export function useAutomationRuns(limit: number, accountId: string | null | undefined, kind: string) {
  return useQuery<AutomationRunsResp>({
    queryKey: ["stats", "automation-runs", limit, accountId, kind] as const,
    enabled: !!accountId,
    queryFn: () => {
      if (!accountId) return { runs: [] };
      const filters = new URLSearchParams({ account_id: accountId, kind });
      return relay.get<AutomationRunsResp>(`/admin/stats/automation-runs?limit=${limit}&${filters}`, { ...BG_CTX, accountId });
    },
    staleTime: 30_000,
    refetchInterval: ssePoll(5 * 60_000, 60_000),
    refetchOnWindowFocus: true,
    placeholderData: keepPreviousData,
  });
}


export type IngestTier = "green" | "yellow" | "red";

export interface IngestAccountRow {
  account_id: string;
  display_name: string | null;
  last_scan_at: string | null;
  current_status: string;
  last_error: string | null;
  consecutive_failures: number;
  paused_until: string | null;
  rows_inserted_total: number;
  rows_patched_total: number;
  fully_backfilled: boolean;
  full_walk_failures: number;
  minutes_since_scan: number | null;
  tier: IngestTier;
}

export interface IngestHealthResp extends CellPartial {
  overall_status: IngestTier;
  as_of: string;
  accounts: IngestAccountRow[];
}

const INGEST_HEALTH_KEY = ["stats", "ingest-health"] as const;

export function useIngestHealth() {
  return useQuery<IngestHealthResp>({
    queryKey: INGEST_HEALTH_KEY,
    queryFn: () =>
      acrossCellsPartial<IngestHealthResp>("/admin/ingest/transactions/health", mergeIngestHealth, BG_CTX),
    staleTime: 30_000,
    // eslint-disable-next-line local/no-fixed-polling -- ingest staleness grows with time, no event when a feed goes quiet
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
    placeholderData: keepPreviousData,
  });
}

export function useIngestRun() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (accountId: string) =>
      relay.post(`/admin/ingest/transactions/${accountId}/run`, {}, BG_CTX),
    onSuccess: () => qc.invalidateQueries({ queryKey: INGEST_HEALTH_KEY }),
  });
}

export function useIngestPause() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ accountId, hours }: { accountId: string; hours: number }) =>
      relay.post(
        `/admin/ingest/transactions/${accountId}/pause`,
        { duration_hours: hours },
        BG_CTX,
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: INGEST_HEALTH_KEY }),
  });
}

export function useIngestResume() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (accountId: string) =>
      relay.post(`/admin/ingest/transactions/${accountId}/resume`, {}, BG_CTX),
    onSuccess: () => qc.invalidateQueries({ queryKey: INGEST_HEALTH_KEY }),
  });
}


export type AttributeTo = number | "no_one" | null;

export function useAttributeTip() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ txId, employeeId, accountId, attributed }: {
      txId: number; employeeId: AttributeTo; accountId: string; attributed?: number | null;
    }) => {
      const cells = cellMode();
      return relay.post(
        `/admin/ingest/transactions/${txId}/attribute`,
        {
          employee_id: employeeId, ...(cells ? { account_id: accountId } : {}),
          ...(attributed === undefined ? {} : { expect: { [txId]: attributed } }),
        },
        cells ? { ...BG_CTX, accountId } : BG_CTX,
      );
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["stats", "orphan-tips"] });
      qc.invalidateQueries({ queryKey: ["stats"] });
    },
  });
}

export const MAX_BATCH = 500;

export interface SaleRef {
  txId: number;
  accountId: string;
  attributed?: number | null;
}

export interface BatchAttributeResp {
  updated: number;
  attributed_employee_id: number | null;
  tx_ids: number[];
  skipped_split: number;
  moved?: number[];
  already?: number[];
  superseded?: number[];
  tx_accounts?: Record<number, string>;
  cells?: CellOutcome[];
  window?: SalesWindow;
}

export interface BatchRetryScope { accountIds: string[]; window: SalesWindow }

const BATCH_ROUTE = "/admin/ingest/transactions/attribute";

async function cellWrite(body: object, accountId: string): Promise<BatchAttributeResp> {
  const t = cellTimeoutSignal(undefined, CELL_FANOUT_TIMEOUT_MS);
  try {
    return await relay.post<BatchAttributeResp>(BATCH_ROUTE, body, { ...BG_CTX, accountId }, t.signal);
  } finally {
    t.clear();
  }
}

async function clockEventAcrossCells(
  employeeId: AttributeTo, clockEventId: number, retry?: BatchRetryScope,
): Promise<BatchAttributeResp> {
  const w = retry?.window ?? await relay.get<SalesWindow>(`/admin/shifts/clock-events/${clockEventId}/sales-window`, BG_CTX);
  const asked = (id: string) => !retry || retry.accountIds.includes(id);
  const posts = windowPosts(w, await loadCellMap()).filter((p) => asked(p.accountId));
  const routed = new Set(posts.map((p) => p.accountId));
  const unmapped = w.employee_id == null ? [] : [...new Set(w.spans.map((s) => s.account_id))]
    .filter((id) => asked(id) && !routed.has(id));
  const settled = await Promise.allSettled(posts.map((p) => cellWrite({
    employee_id: employeeId, account_id: p.accountId,
    clock_window: { employee_id: w.employee_id, spans: p.spans, clock: w.clock.filter((s) => s.account_id === p.accountId) },
  }, p.accountId)));
  const merged = mergeCellAnswers(posts, settled, unmapped);
  return { ...merged, cells: reconcileAsked(merged.cells, retry?.accountIds), window: w };
}

export async function postBatchAttribute(
  { employeeId, sales, clockEventId, retry }: {
    employeeId: AttributeTo; sales?: SaleRef[]; clockEventId?: number; retry?: BatchRetryScope;
  },
): Promise<BatchAttributeResp> {
  if (clockEventId != null) {
    if (cellMode()) return clockEventAcrossCells(employeeId, clockEventId, retry);
    const r = await relay.post<BatchAttributeResp>(BATCH_ROUTE, { employee_id: employeeId, clock_event_id: clockEventId }, BG_CTX);
    return { ...r, cells: boxOutcomes(r, (tx) => r.tx_accounts?.[tx]) };
  }
  const refs = sales ?? [];
  const expect = (rs: SaleRef[]) => Object.fromEntries(rs.flatMap((r) => (r.attributed === undefined ? [] : [[r.txId, r.attributed]])));
  if (!cellMode()) {
    const r = await relay.post<BatchAttributeResp>(
      BATCH_ROUTE, { employee_id: employeeId, tx_ids: [...new Set(refs.map((x) => x.txId))], expect: expect(refs) }, BG_CTX);
    const accountOf = new Map(refs.map((x) => [x.txId, x.accountId]));
    return { ...r, cells: boxOutcomes(r, (tx) => accountOf.get(tx)) };
  }
  const byAccount = new Map<string, number[]>();
  for (const r of refs) {
    const ids = byAccount.get(r.accountId) ?? [];
    if (!ids.includes(r.txId)) ids.push(r.txId);
    byAccount.set(r.accountId, ids);
  }
  const posts = groupByCell([...byAccount.keys()], await loadCellMap())
    .flatMap(([cell, ids]) => ids.map((accountId) => ({ cell, accountId })));
  const routed = new Set(posts.map((p) => p.accountId));
  const settled = await Promise.allSettled(posts.map(({ accountId }) => cellWrite({
    employee_id: employeeId, tx_ids: byAccount.get(accountId), account_id: accountId,
    expect: expect(refs.filter((r) => r.accountId === accountId)),
  }, accountId)));
  return mergeCellAnswers(posts, settled, [...byAccount.keys()].filter((id) => !routed.has(id)));
}

export function useBatchAttribute() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: postBatchAttribute,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["stats"] });
      qc.invalidateQueries({ queryKey: ["shifts"] });
    },
  });
}


export interface CandidateChatter {
  employee_id: number;
  name: string | null;
  last_at: string | null;
}
export interface SaleNeedingAttribution {
  id: number;
  account_id: string;
  fan_id: FanId | null;
  kind: string;
  status: string;
  amount_cents: number;
  currency: string;
  occurred_at: string | null;
  description: string | null;
  attributed_employee_id: number | null;
  attributed_employee_name: string | null;
  candidate_chatters: CandidateChatter[];
}
export interface SalesNeedingAttributionResp extends CellPartial {
  rows: SaleNeedingAttribution[];
}

export interface OrphanTipsOpts {
  from: string | null;
  to: string | null;
  includeAssigned: boolean;
}

export function useSalesNeedingAttribution(opts: OrphanTipsOpts) {
  const { from, to, includeAssigned } = opts;
  return useQuery<SalesNeedingAttributionResp>({
    queryKey: ["stats", "sales-attr", from, to, includeAssigned] as const,
    queryFn: () => {
      const qs = new URLSearchParams({ limit: "200" });
      if (from) qs.set("from", from);
      if (to) qs.set("to", to);
      if (includeAssigned) qs.set("include_assigned", "true");
      return acrossCellsPartial<SalesNeedingAttributionResp>(
        `/admin/ingest/transactions/sales-needing-attribution?${qs.toString()}`,
        (parts) => mergeSalesAttr(parts, 200),
        BG_CTX,
      );
    },
    staleTime: 30_000,
    refetchOnWindowFocus: true,
    placeholderData: keepPreviousData,
  });
}


export interface OfProfile {
  id?: number;
  username?: string | null;
  name?: string | null;
  avatar?: string | null;
  avatarThumbs?: { c50?: string | null; c144?: string | null } | null;
  subscribePrice?: number | null;
  isFree?: boolean | null;
}

export function useAccountProfile(accountId: string | null | undefined) {
  return useQuery<OfProfile | null>({
    ...ofProfileQuery<OfProfile>(accountId),
    staleTime: 30 * 60_000,
    placeholderData: keepPreviousData,
  });
}


export interface OfSubscriberCounts {
  active: number;
  all: number;
  expired: number;
}

export function useOfSubscriberCounts(accountId: string | null | undefined) {
  return useQuery<OfSubscriberCounts | null>({
    queryKey: [REFRESH_KEYS.subscriberCounts, accountId] as const,
    enabled: !!accountId,
    queryFn: async ({ signal }) => {
      try {
        const r = await relay.get<{ subscribers?: Record<string, number> }>(
          "/api/of/v2/subscriptions/count/all",
          { accountId: accountId!, priority: "background" }, signal,
        );
        // subscribers.* = fans of this model; subscriptions.* is the other direction, never a fan count.
        const s = r?.subscribers ?? {};
        return {
          active: Number(s.active ?? 0),
          all: Number(s.all ?? 0),
          expired: Number(s.expired ?? 0),
        };
      } catch {
        return null;
      }
    },
    staleTime: 30 * 60_000,
    gcTime: 24 * 60 * 60_000,
    refetchOnWindowFocus: false,
    retry: false,
    placeholderData: keepPreviousData,
  });
}

const NO_CHART = { data: null, isPending: false } as const;

export function useOfNewFans(
  accountId: string | null | undefined,
  from: string | null,
  to: string | null,
  platform: AccountPlatform,
) {
  const charted = can(platform, "subscriber_chart");
  const q = useQuery<number | null>({
    queryKey: [REFRESH_KEYS.newFans, accountId, from, to] as const,
    enabled: !!accountId && charted,
    queryFn: async ({ signal }) => {
      try {
        const qs = new URLSearchParams();
        if (from) qs.set("start", from);
        if (to) qs.set("end", to);
        const r = await relay.get<{
          subscribers?: number;
          subscribes?: Array<{ count?: number }>;
        }>(
          `/api/of/v2/subscriptions/subscribers/chart?${qs.toString()}`,
          { accountId: accountId!, priority: "background" }, signal,
        );
        // `subscribers` is OF's own header count (right for free and paid pages); `earnings` is paid-only.
        if (typeof r?.subscribers === "number") return r.subscribers;
        const arr = Array.isArray(r?.subscribes) ? r.subscribes : [];
        return arr.reduce((sum, pt) => sum + Number(pt?.count ?? 0), 0);
      } catch {
        return null;
      }
    },
    staleTime: 30 * 60_000,
    gcTime: 24 * 60 * 60_000,
    refetchOnWindowFocus: false,
    retry: false,
    placeholderData: keepPreviousData,
  });
  return charted ? { data: q.data, isPending: q.isPending } : NO_CHART;
}


export interface FanDataRow {
  account_id: string;
  fan_name: string;
  fan_id: FanId;
  chat_id: number;
  nickname: string;
  short_bio: string;
  bullet_points: string;
  q1: string; q2: string; q3: string;
  tease1: string; tease2: string; tease3: string;
  total_spend: number | null;
  message_count: number;
  last_updated: string;
  note_on_of: string;
  language?: string | null;
  currency: string | null;
}
export interface FanDataResp {
  rows: FanDataRow[];
  count: number;
  has_more?: boolean;
  columns: string[];
}

export function usePerFanData(accountId: string, limit = 50, q = "") {
  const needle = q.trim();
  return useInfiniteQuery<FanDataResp>({
    queryKey: ["stats", "per-fan-data", accountId, limit, needle] as const,
    initialPageParam: 0,
    queryFn: ({ pageParam }) => {
      const qs = new URLSearchParams({ account_id: accountId, limit: String(limit), offset: String(pageParam) });
      if (needle) qs.set("q", needle);
      return relay.get<FanDataResp>(`/admin/stats/per-fan-data?${qs}`, BG_CTX);
    },
    getNextPageParam: (last, all) => (last.has_more ? all.reduce((n, p) => n + p.rows.length, 0) : undefined),
    staleTime: CACHE.staleTime, gcTime: CACHE.gcTime, refetchOnWindowFocus: true, refetchOnMount: "always",
  });
}


export type FanReportSort = "total" | "tips" | "ppv" | "subs";

export interface TopFanRow {
  account_id: string;
  fan_id: FanId;
  fan_name: string | null;
  username: string | null;
  total_cents: number;
  net_or_80_cents: number;
  tips_cents: number;
  ppv_cents: number;
  subs_cents: number;
  subscribed_at: string | null;
  currency: string | null;
}
export interface TrafficRow {
  account_id: string;
  kind: "trial" | "promo" | null;
  of_id: number | null;
  name: string | null;
  source: string | null;
  fans: number;
  total_cents: number;
}
export interface FanGrowthRow {
  day: string;
  new_fans: number;
  renewed_fans: number;
}
export interface FanReportResp {
  top_fans: TopFanRow[];
  traffic: TrafficRow[];
  growth: FanGrowthRow[];
  currency?: string;
  subtotals?: Subtotal[];
}

export function fanReportQuery(
  from: string | null, to: string | null, accountId: string, sort: FanReportSort,
): URLSearchParams {
  const qs = new URLSearchParams();
  if (from) qs.set("from", from);
  if (to) qs.set("to", to);
  qs.set("account_id", accountId);
  qs.set("sort", sort);
  return qs;
}

export function useFanReport(
  from: string | null, to: string | null, accountId: string, sort: FanReportSort,
) {
  return useQuery<FanReportResp>({
    queryKey: ["stats", "fan-report", from, to, accountId, sort] as const,
    queryFn: () => relay.get<FanReportResp>(
      `/admin/stats/fan-report?${fanReportQuery(from, to, accountId, sort).toString()}`, BG_CTX),
    ...CACHE,
  });
}


export function useStatsRefresh(extra?: string) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const refresh = () => {
    setBusy(true);
    const roots = extra ? ["stats", extra] : ["stats"];
    void Promise.allSettled(roots.map((root) => qc.invalidateQueries({ queryKey: [root] })))
      .finally(() => setBusy(false));
  };
  return { refresh, busy };
}


export interface ChatExportRow {
  fan_id: FanId;
  name: string | null;
  username: string | null;
  first_at: string | null;
  last_at: string | null;
  chat_cents: number;
  unverified_cents: number;
  lifetime_cents: number;
  cut_at: string | null;
  made_cents: number;
  msgs: number;
  history_complete: boolean;
  ai_sold: boolean;
  currency: string;
  pull: "queued" | "running" | null;
  pull_result: ChatPullResult | null;
}
export type ChatPullResult = "complete" | "stalled" | "rate_limited" | "error" | "gone" | "session_expired" | "empty";
export type ChatPullStatus = Pick<ChatExportRow, "fan_id" | "pull" | "pull_result">;
export interface ChatExportResp {
  account_id: string;
  rows: ChatExportRow[];
  total: number;
  offset: number;
  has_more: boolean;
  currency: string;
}
export interface ChatThreadMsg {
  id: number;
  dir: "in" | "out";
  body: string;
  at: string;
  price_cents: number;
  bought: boolean;
  tip: boolean;
  unsent: boolean;
  mass: boolean;
  ai: string | null;
  n_media: number;
}
export interface ChatThreadPage {
  messages: ChatThreadMsg[];
  next: string | null;
  history_complete: boolean;
  currency: string;
}
export const CHAT_PULL_POLL_MS = 3000;

export function useChatExport(accountId: string, minCents: number, maxCents: number, offset: number, limit = 50) {
  return useQuery<ChatExportResp>({
    queryKey: ["stats", "chat-export", accountId, minCents, maxCents, offset, limit] as const,
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams({
        account_id: accountId, min_cents: String(minCents), max_cents: String(maxCents),
        offset: String(offset), limit: String(limit),
      });
      return relay.get<ChatExportResp>(`/admin/stats/chat-export?${qs}`, { ...BG_CTX, cellAccountId: accountId }, signal);
    },
    ...CACHE,
    enabled: !!accountId,
    // eslint-disable-next-line local/no-fixed-polling -- no SSE event for pull progress; polls only while a pull is queued or running
    refetchInterval: (q) => (q.state.status !== "error" && q.state.data?.rows.some((r) => r.pull) ? CHAT_PULL_POLL_MS : false),
  });
}

export function fetchChatThread(
  accountId: string, fanId: FanId, until: string | null, after: string | null, limit = 200, signal?: AbortSignal,
): Promise<ChatThreadPage> {
  const qs = new URLSearchParams({ account_id: accountId, fan_id: String(fanId), limit: String(limit) });
  if (until) qs.set("until", until);
  if (after) qs.set("after", after);
  return relay.get<ChatThreadPage>(`/admin/stats/chat-export/thread?${qs}`, { ...BG_CTX, cellAccountId: accountId }, signal);
}

export function useChatThread(accountId: string, fanId: FanId, until: string | null, enabled: boolean) {
  return useInfiniteQuery<ChatThreadPage>({
    queryKey: ["stats", "chat-export-thread", accountId, fanId, until] as const,
    queryFn: ({ pageParam }) => fetchChatThread(accountId, fanId, until, pageParam as string | null),
    initialPageParam: null,
    getNextPageParam: (last) => last.next,
    enabled,
    staleTime: 30_000,
  });
}

export function startChatPull(accountId: string, fanIds: FanId[], signal?: AbortSignal): Promise<unknown> {
  const qs = new URLSearchParams({ account_id: accountId });
  return relay.post(`/admin/stats/chat-export/pull?${qs}`, { fan_ids: fanIds.map(String) }, { cellAccountId: accountId }, signal);
}

export function fetchChatPullStatuses(accountId: string, fanIds: FanId[], signal?: AbortSignal) {
  const qs = new URLSearchParams({ account_id: accountId });
  for (const id of fanIds) qs.append("fan_id", String(id));
  return relay.get<{ statuses: ChatPullStatus[] }>(
    `/admin/stats/chat-export/pull?${qs}`, { ...BG_CTX, cellAccountId: accountId }, signal,
  );
}
