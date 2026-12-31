"use client";


import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useQueries, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { relay, type OFChatItem } from "@/lib/relay";
import { compareFanIds, type FanId } from "@/lib/fanId";
import { registerIdentityReset } from "@/lib/identityReset";
import { BURST_IDLE, burstSettled, burstStep } from "@/lib/burstSettle";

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
export const LOOSE_BATCHES_MAX = 8;
export const PACK_FANS = 50;

interface AccountBatches { byFan: Map<string, string>; batches: Map<string, string[]> }
let assigned = new WeakMap<QueryClient, Map<string, AccountBatches>>();
registerIdentityReset(() => { assigned = new WeakMap(); });

let packRound = 0;
const onPacked = new Set<() => void>();
const currentPackRound = () => packRound;
function subscribePacks(fn: () => void): () => void {
  onPacked.add(fn);
  return () => { onPacked.delete(fn); };
}
function regroupAll(): void {
  packRound++;
  for (const fn of [...onPacked]) fn();
}

function accountBatches(qc: QueryClient, accountId: string): AccountBatches {
  let byAcct = assigned.get(qc);
  if (!byAcct) assigned.set(qc, (byAcct = new Map()));
  let a = byAcct.get(accountId);
  if (!a) byAcct.set(accountId, (a = { byFan: new Map(), batches: new Map() }));
  return a;
}

function onScreen(qc: QueryClient, accountId: string, key: string): boolean {
  return !!qc.getQueryCache().find({ queryKey: ["fan-spend", accountId, key], exact: true })?.getObserversCount();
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
    if (onScreen(qc, accountId, k)) continue;
    a.batches.delete(k);
    for (const id of fans) if (a.byFan.get(id) === k) a.byFan.delete(id);
  }
  return [...keys];
}

function packLooseBatches(qc: QueryClient, accountId: string): boolean {
  const a = accountBatches(qc, accountId);
  const loose = [...a.batches].filter(([key, fans]) => fans.length < PACK_FANS && onScreen(qc, accountId, key));
  if (loose.length <= LOOSE_BATCHES_MAX) return false;
  const settled = loose.flatMap(([key, fans]) => {
    const st = qc.getQueryState<SpendBatchResp>(["fan-spend", accountId, key]);
    return st?.data && st.status === "success" && st.fetchStatus === "idle" && !st.isInvalidated
      ? [{ key, fans, data: st.data, at: st.dataUpdatedAt }] : [];
  }).sort((x, y) => y.fans.length - x.fans.length);
  let packed = false;
  while (settled.length > 1) {
    const parts = [settled.shift()!];
    let n = parts[0].fans.length;
    while (settled.length && n + settled[0].fans.length <= PACK_FANS) {
      n += settled[0].fans.length;
      parts.push(settled.shift()!);
    }
    if (parts.length < 2) continue;
    const fans = parts.flatMap((p) => p.fans).sort(compareFanIds);
    const key = fans.join(",");
    const newest = parts.reduce((x, y) => (y.at > x.at ? y : x));
    qc.setQueryData<SpendBatchResp>(
      ["fan-spend", accountId, key],
      { ...newest.data, spend: Object.assign({}, ...parts.map((p) => p.data.spend)) },
      { updatedAt: Math.min(...parts.map((p) => p.at)) },
    );
    for (const p of parts) a.batches.delete(p.key);
    a.batches.set(key, fans);
    for (const id of fans) a.byFan.set(id, key);
    packed = true;
  }
  return packed;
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

function sigFans(sig: string): Map<string, Set<string>> {
  const m = new Map<string, Set<string>>();
  for (const line of sig ? sig.split("\n") : []) {
    const [accountId, ids] = line.split("\t");
    m.set(accountId, new Set(ids.split(",")));
  }
  return m;
}

function grownAccounts(rawSig: string, committedSig: string): string {
  const committed = sigFans(committedSig);
  const out: string[] = [];
  for (const [accountId, ids] of sigFans(rawSig)) {
    const had = committed.get(accountId);
    for (const id of ids) {
      if (!had?.has(id)) { out.push(accountId); break; }
    }
  }
  return out.join("\n");
}

function useSpendGroups(rows: OFChatItem[]): { groups: SpendGroup[]; deferred: string } {
  const qc = useQueryClient();
  const rawSig = fanIdsSig(rows);
  const [, bump] = useState(0);
  const round = useSyncExternalStore(subscribePacks, currentPackRound, currentPackRound);
  const stateRef = useRef({ committedSig: rawSig, burst: BURST_IDLE });
  const { committedSig } = stateRef.current;
  const decision = useMemo(() => (
    rawSig !== committedSig && unassignedState(qc, rawSig) === "warm"
      ? burstStep(stateRef.current.burst, Date.now())
      : null
  ), [qc, rawSig, committedSig]);
  const shouldDefer = decision?.kind === "defer";
  const effectiveSig = shouldDefer ? committedSig : rawSig;
  const deferred = shouldDefer ? grownAccounts(rawSig, committedSig) : "";
  useEffect(() => {
    const cur = stateRef.current;
    if (decision?.kind !== "defer") {
      cur.burst = decision ? decision.next : { ...cur.burst, deferStartedAt: null };
      cur.committedSig = rawSig;
      return;
    }
    cur.burst = decision.next;
    const timer = setTimeout(() => {
      cur.committedSig = rawSig;
      cur.burst = burstSettled(Date.now());
      bump((n) => n + 1);
    }, decision.wait);
    return () => clearTimeout(timer);
  }, [rawSig, decision]);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- round: the batches changed under the same fans
  const groups = useMemo(() => (effectiveSig ? effectiveSig.split("\n") : []).flatMap((line) => {
    const [accountId, ids] = line.split("\t");
    return batchKeysFor(qc, accountId, ids.split(",")).map((key) => ({ accountId, key }));
  }), [qc, effectiveSig, round]);
  return { groups, deferred };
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
  deferred: string,
): { spend: Map<string, FanSpend>; settled: boolean; loaded: boolean } {
  const spend = new Map<string, FanSpend>();
  for (const r of results) {
    if (!r.data) continue;
    for (const [k, v] of r.data) spend.set(k, v);
  }
  return {
    spend,
    settled: !deferred && results.every((r) => !r.isFetching && !r.isPending),
    loaded: !deferred && results.every((r) => !r.isPending),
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
  const { groups, deferred } = useSpendGroups(rows);
  const combine = useCallback((results: Parameters<typeof combineSpend>[0]) =>
    combineSpend(results, deferred), [deferred]);
  const queries = useMemo(
    () => groups.map((g) => ({
      ...spendBatchQuery(g),
      staleTime,
      select: selectSpendFor(g.accountId),
    })),
    [groups, staleTime],
  );
  const combined = useQueries({ queries, combine });
  useEffect(() => {
    let packed = false;
    for (const accountId of new Set(groups.map((g) => g.accountId))) packed = packLooseBatches(qc, accountId) || packed;
    if (packed) {
      regroupAll();
      return;
    }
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
  return { ...combined, refetch };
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
