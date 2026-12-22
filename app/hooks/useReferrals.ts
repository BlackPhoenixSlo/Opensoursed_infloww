"use client";


import { type UseQueryResult, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { cellMode } from "@/lib/cellFlag";
import { groupByCell } from "@/lib/cellInbox";
import { abortable, CELL_FANOUT_TIMEOUT_MS, cellPartialError, cellTimeoutSignal, loadCellMap, withCellRead } from "@/lib/cellMap";
import { acrossCellsPartial, type CellPartial, mergeReferrals } from "@/lib/cellStats";
import { relay, type RelayContext } from "@/lib/relay";

const BG_CTX: RelayContext = { priority: "background" };

export interface ReferralsRow { account_id: string; total_cents: number; by_day: { day: string; cents: number }[] }
export interface ReferralsResp extends CellPartial { rows: ReferralsRow[]; unavailable: string[]; refreshing?: string[] }

export type ReferralsQuery = Omit<UseQueryResult<ReferralsResp>, "data"> & { data: ReferralsResp | undefined };

export function useReferrals(
  from: string | null, to: string | null, accountId?: string | null, enabled = true,
): ReferralsQuery {
  const id = accountId === "__all__" ? null : accountId ?? null;
  const principalId = usePrincipalId();
  const q = useQuery<ReferralsResp>({
    queryKey: ["stats", "referrals", principalId, from, to, id],
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams({ from: from!, to: to! });
      if (!id) return acrossCellsPartial<ReferralsResp>(`/admin/stats/referrals?${qs.toString()}`, mergeReferrals, { ...BG_CTX, signal });
      if (cellMode() && id.includes(",")) return referralsPerCreator(qs, id.split(","), signal);
      qs.set("account_id", id);
      return relay.get<ReferralsResp>(`/admin/stats/referrals?${qs.toString()}`, BG_CTX, signal);
    },
    enabled: enabled && !!from && !!to,
    staleTime: 60_000,
    refetchInterval: (query) => referralsPollMs(query.state),
  });
  return q.isError ? { ...q, data: undefined } : q;
}

export const referralsPollMs = (s: { status: string; data?: ReferralsResp }): number | false =>
  (s.status === "success" && referralsRefreshing(s.data) ? 5_000 : false);

export const referralsRefreshing = (r: ReferralsResp | undefined): boolean => !!r?.refreshing?.length;

export function referralsPerCreator(qs: URLSearchParams, ids: string[], signal?: AbortSignal): Promise<ReferralsResp> {
  return withCellRead(async () => {
    const groups = groupByCell(ids, await loadCellMap());
    const placed = new Set(groups.flatMap(([, accounts]) => accounts));
    const failed = new Set<string>();
    const parts = await Promise.all(groups.flatMap(([cellId, accounts]) => accounts.map(async (account) => {
      const params = new URLSearchParams(qs);
      params.set("account_id", account);
      const t = cellTimeoutSignal(signal, CELL_FANOUT_TIMEOUT_MS);
      try {
        return await abortable(
          relay.get<ReferralsResp>(`/admin/stats/referrals?${params}`, { ...BG_CTX, cellId }, t.signal),
          t.signal,
        );
      } catch (err) {
        if (signal?.aborted) throw err;
        if (cellPartialError(err)) failed.add(cellId);
        return { rows: [], unavailable: [account] };
      } finally {
        t.clear();
      }
    })));
    const merged = mergeReferrals([...parts, { rows: [], unavailable: ids.filter((a) => !placed.has(a)) }]);
    return failed.size ? { ...merged, failedCells: [...failed].sort((a, b) => a.localeCompare(b)) } : merged;
  });
}

export function dayIn(iso: string, timeZone: string | null): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: timeZone ?? undefined, year: "numeric", month: "2-digit", day: "2-digit" })
    .format(new Date(iso));
}

export type ReferralsGap = "none" | "some" | "all";
export function referralsGap(q: { isError: boolean; data?: ReferralsResp }): ReferralsGap {
  if (q.isError) return "all";
  if (!q.data?.unavailable?.length && !q.data?.failedCells?.length) return "none";
  return (q.data.rows ?? []).length === 0 ? "all" : "some";
}

export const referralsShown = (q: { isLoading: boolean; isError: boolean; data?: ReferralsResp }): boolean =>
  !q.isLoading && referralsGap(q) !== "all";

export function referralsTotal(r: ReferralsResp | undefined): number {
  return (r?.rows ?? []).reduce((a, row) => a + row.total_cents, 0);
}

// Referral earnings are OF's payout, so net == gross; OF buckets days in its own zone, hours off the ledger's.
export function referralsAsRevenue(r: ReferralsResp | undefined) {
  const row = (cents: number) => ({ kind: "referral", total_cents: cents, net_cents: cents, count: 0 });
  const days = new Map<string, number>();
  for (const c of r?.rows ?? []) for (const d of c.by_day) days.set(d.day, (days.get(d.day) ?? 0) + d.cents);
  return {
    kind: { rows: r ? [{ day: null, ...row(referralsTotal(r)) }] : [], currency: "USD" },
    day: { rows: [...days].map(([day, cents]) => ({ day, ...row(cents), kind: null, by_kind: [row(cents)] })), currency: "USD" },
  };
}

export function useReferralRevenue(
  current: [string | null, string | null], prior: [string | null, string | null],
  accountId: string | null | undefined, enabled: boolean,
) {
  const now = useReferrals(current[0], current[1], accountId, enabled);
  const before = useReferrals(prior[0], prior[1], accountId, enabled);
  const rev = useMemo(() => referralsAsRevenue(now.data), [now.data]);
  const priorRev = useMemo(() => referralsAsRevenue(before.data), [before.data]);
  return { now, before, rev, priorRev };
}
