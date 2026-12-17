"use client";


import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueries, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { relay, type OFChatItem } from "@/lib/relay";
import { compareFanIds, type FanId } from "@/lib/fanId";
import { registerIdentityReset } from "@/lib/identityReset";

export interface FanSpend {
  spend_cents: number | null;
  expired_at: string | null;
  subscription_status: string | null;
  last_purchase_at: string | null;
  currency: string | null;
  ppv: ManualPpv | null;
}

export interface SpendBatchResp {
  spend: Record<string, {
    spend_cents: number | null;
    last_purchase_at: string | null;
    subscription_status: string | null;
    expired_at: string | null;
    ppv_sent?: number;
    ppv_bought?: number;
    ppv_highest_cents?: number | null;
    ppv_lowest_cents?: number | null;
  }>;
  currency?: string | null;
}

const CHUNK = 200;
const DAY_MS = 24 * 60 * 60 * 1000;

function chunk<T>(arr: T[], size: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < arr.length; i += size) out.push(arr.slice(i, i + size));
  return out;
}

interface SpendGroup { accountId: string; key: string }

const MAX_FANS_PER_ACCOUNT = 2000;

interface AccountBatches { byFan: Map<string, string>; batches: Map<string, string[]> }
let assigned = new WeakMap<QueryClient, Map<string, AccountBatches>>();
registerIdentityReset(() => { assigned = new WeakMap(); });

function accountBatches(qc: QueryClient, accountId: string): AccountBatches {
  let byAcct = assigned.get(qc);
  if (!byAcct) assigned.set(qc, (byAcct = new Map()));
  let a = byAcct.get(accountId);
  if (!a) byAcct.set(accountId, (a = { byFan: new Map(), batches: new Map() }));
  return a;
}

function batchKeysFor(qc: QueryClient, accountId: string, ids: string[]): string[] {
  const a = accountBatches(qc, accountId);
  const keys = new Set<string>();
  for (const id of ids) {
    const k = a.byFan.get(id);
    if (k) keys.add(k);
  }
  for (const k of keys) {
    const fans = a.batches.get(k)!;
    a.batches.delete(k);
    a.batches.set(k, fans);
  }
  // Sorted so one set always yields the same keys; not `a - b`, NaN on a snowflake id.
  for (const c of chunk(ids.filter((id) => !a.byFan.has(id)).sort(compareFanIds), CHUNK)) {
    const k = c.join(",");
    a.batches.set(k, c);
    for (const id of c) a.byFan.set(id, k);
    keys.add(k);
  }
  for (const [k, fans] of a.batches) {
    if (a.byFan.size <= MAX_FANS_PER_ACCOUNT) break;
    if (keys.has(k)) continue;
    if (qc.getQueryCache().find({ queryKey: ["fan-spend", accountId, k], exact: true })?.getObserversCount()) continue;
    a.batches.delete(k);
    for (const id of fans) if (a.byFan.get(id) === k) a.byFan.delete(id);
  }
  return [...keys];
}

function fanIdsSig(rows: OFChatItem[]): string {
  const byAcct = new Map<string, Set<string>>();
  for (const r of rows) {
    const aid = r.__accountId;
    if (!aid) continue;
    if (!byAcct.has(aid)) byAcct.set(aid, new Set());
    byAcct.get(aid)!.add(String(r.withUser.id));
  }
  return Array.from(byAcct, ([aid, ids]) => `${aid}\t${Array.from(ids).sort(compareFanIds).join(",")}`).join("\n");
}

export const SPEND_BURST_SETTLE_MS = 250;
export const SPEND_BURST_MAX_WAIT_MS = 1_000;

function unassignedState(qc: QueryClient, sig: string): "none" | "cold" | "warm" {
  if (!sig) return "none";
  let warm = false;
  for (const line of sig.split("\n")) {
    const [accountId, ids] = line.split("\t");
    const a = accountBatches(qc, accountId);
    if (a.byFan.size === 0) return "cold";
    for (const id of ids.split(",")) if (!a.byFan.has(id)) warm = true;
  }
  return warm ? "warm" : "none";
}

function useSpendGroups(rows: OFChatItem[]): SpendGroup[] {
  const qc = useQueryClient();
  const rawSig = fanIdsSig(rows);
  const [, bump] = useState(0);
  const stateRef = useRef({
    committedSig: rawSig,
    pendingUnassignedSig: null as string | null,
    lastUnassignedAt: -Infinity,
    rapid: 0,
    deferring: false,
    deferStartedAt: -Infinity,
  });
  const st = stateRef.current;
  const changed = rawSig !== st.committedSig;
  const uState = changed
    ? (st.pendingUnassignedSig === rawSig ? "warm" : unassignedState(qc, rawSig))
    : "none";
  const unassigned = uState === "warm";
  if (unassigned) st.pendingUnassignedSig = rawSig;
  const now = Date.now();
  const maxWaitReached = st.deferring && now - st.deferStartedAt >= SPEND_BURST_MAX_WAIT_MS;
  const shouldDefer = unassigned
    && !maxWaitReached
    && (st.deferring || (now - st.lastUnassignedAt < SPEND_BURST_SETTLE_MS && st.rapid >= 1));
  const effectiveSig = shouldDefer ? st.committedSig : rawSig;
  useEffect(() => {
    const cur = stateRef.current;
    if (!shouldDefer) {
      if (unassigned) {
        const tNow = Date.now();
        const fast = tNow - cur.lastUnassignedAt < SPEND_BURST_SETTLE_MS;
        cur.lastUnassignedAt = tNow;
        cur.rapid = maxWaitReached ? 1 : (fast ? cur.rapid + 1 : 1);
      }
      cur.committedSig = rawSig;
      cur.pendingUnassignedSig = null;
      cur.deferring = false;
      cur.deferStartedAt = -Infinity;
      return;
    }
    const tNow = Date.now();
    if (!cur.deferring) cur.deferStartedAt = tNow;
    cur.deferring = true;
    cur.lastUnassignedAt = tNow;
    const remaining = Math.max(0, SPEND_BURST_MAX_WAIT_MS - (tNow - cur.deferStartedAt));
    const wait = Math.min(SPEND_BURST_SETTLE_MS, remaining);
    const timer = setTimeout(() => {
      cur.committedSig = rawSig;
      cur.pendingUnassignedSig = null;
      cur.lastUnassignedAt = Date.now();
      cur.rapid = 0;
      cur.deferring = false;
      cur.deferStartedAt = -Infinity;
      bump((n) => n + 1);
    }, wait);
    return () => clearTimeout(timer);
  }, [rawSig, shouldDefer, unassigned, maxWaitReached]);
  return useMemo(() => (effectiveSig ? effectiveSig.split("\n") : []).flatMap((line) => {
    const [accountId, ids] = line.split("\t");
    return batchKeysFor(qc, accountId, ids.split(",")).map((key) => ({ accountId, key }));
  }), [qc, effectiveSig]);
}

function spendBatchQuery(g: SpendGroup) {
  return {
    queryKey: ["fan-spend", g.accountId, g.key] as const,
    queryFn: () => {
      const qs = new URLSearchParams({ ids: g.key });
      return relay.get<SpendBatchResp>(`/admin/fans/${g.accountId}/spend-batch?${qs.toString()}`);
    },
    refetchOnWindowFocus: false,
  };
}

export interface ManualPpv {
  sent: number;
  bought: number;
  highestCents: number;
  lowestCents: number;
}

// One select per account for the module's life: a fresh select/Map each render re-renders the observer in a loop.
const selectByAccount = new Map<string, (resp: SpendBatchResp) => Map<string, FanSpend>>();
function selectSpendFor(accountId: string) {
  let fn = selectByAccount.get(accountId);
  if (!fn) {
    fn = (resp) => {
      const m = new Map<string, FanSpend>();
      for (const [fidStr, entry] of Object.entries(resp.spend ?? {})) {
        m.set(`${accountId}:${fidStr}`, {
          spend_cents: entry.spend_cents,
          expired_at: entry.expired_at,
          subscription_status: entry.subscription_status,
          last_purchase_at: entry.last_purchase_at,
          currency: resp.currency === undefined ? "USD" : resp.currency,
          ppv: entry.ppv_sent ? {
            sent: entry.ppv_sent,
            bought: entry.ppv_bought ?? 0,
            highestCents: entry.ppv_highest_cents!,
            lowestCents: entry.ppv_lowest_cents!,
          } : null,
        });
      }
      return m;
    };
    selectByAccount.set(accountId, fn);
  }
  return fn;
}

function combineSpend(
  results: Array<{ data?: Map<string, FanSpend>; isFetching: boolean; isPending: boolean }>,
): { spend: Map<string, FanSpend>; settled: boolean; loaded: boolean } {
  const spend = new Map<string, FanSpend>();
  for (const r of results) {
    if (!r.data) continue;
    for (const [k, v] of r.data) spend.set(k, v);
  }
  return {
    spend,
    settled: results.every((r) => !r.isFetching && !r.isPending),
    loaded: results.every((r) => !r.isPending),
  };
}

export function useFanSpendBatch(
  rows: OFChatItem[],
  { staleTime }: { staleTime: number },
): {
  spend: Map<string, FanSpend>;
  settled: boolean;
  loaded: boolean;
  refetch: (accountIds?: ReadonlySet<string>) => Promise<unknown>;
} {
  const qc = useQueryClient();
  const groups = useSpendGroups(rows);
  const queries = useMemo(
    () => groups.map((g) => ({
      ...spendBatchQuery(g),
      staleTime,
      select: selectSpendFor(g.accountId),
    })),
    [groups, staleTime],
  );
  const { spend, settled, loaded } = useQueries({ queries, combine: combineSpend });
  useEffect(() => {
    const now = Date.now();
    for (const g of groups) {
      const { queryKey } = spendBatchQuery(g);
      const st = qc.getQueryState(queryKey);
      if (st?.status === "success" && st.fetchStatus === "idle" && now - st.dataUpdatedAt >= staleTime) {
        void qc.refetchQueries({ queryKey, exact: true }, { cancelRefetch: false });
      }
    }
  }, [qc, groups, staleTime]);
  const refetch = useCallback(
    (accountIds?: ReadonlySet<string>) => Promise.all(
      groups
        .filter((g) => !accountIds || accountIds.has(g.accountId))
        .map((g) => qc.refetchQueries({ queryKey: spendBatchQuery(g).queryKey, exact: true })),
    ),
    [qc, groups],
  );
  return { spend, settled, loaded, refetch };
}

export function useFanSpend(rows: OFChatItem[]): { spend: Map<string, FanSpend>; loaded: boolean } {
  return useFanSpendBatch(rows, { staleTime: DAY_MS });
}

export function freshestFirst(qc: QueryClient, queryKey: readonly unknown[]) {
  return qc.getQueryCache().findAll({ queryKey })
    .sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt);
}

export function cachedSpendBatch(qc: QueryClient, accountId: string, fanId: FanId): SpendBatchResp | null {
  const id = String(fanId);
  for (const q of freshestFirst(qc, ["fan-spend", accountId])) {
    const resp = q.state.data as SpendBatchResp | undefined;
    if (resp?.spend?.[id]) return resp;
  }
  return null;
}

export function useFanSpendEntry(accountId: string, fanId: FanId, enabled: boolean) {
  const id = String(fanId);
  return useQuery({
    ...spendBatchQuery({ accountId, key: id }),
    enabled,
    staleTime: 60_000,
    select: (resp: SpendBatchResp) => resp.spend?.[id] ?? null,
  });
}
