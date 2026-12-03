"use client";


import { useCallback, useEffect, useMemo, useReducer } from "react";
import { queryOptions, skipToken, useQueries, useQuery, type QueryClient, type QueryFunctionContext } from "@tanstack/react-query";

import { useFallbackPlatform } from "@/lib/platform";
import { findAccountRow, useAccountRows } from "@/hooks/useAccountRow";
import { canOrFallback, useCanOrFallback } from "@/hooks/useCan";
import { relay } from "@/lib/relay";

export interface OnlineFan {
  id: string;
  name?: string | null;
  username?: string | null;
  avatar?: string | null;
}

export type OnlineIdsResp = {
  ids?: string[];
  fans?: OnlineFan[];
  capped?: boolean;
  pending?: boolean;
  stale?: boolean;
  partial?: boolean;
  refreshing?: boolean;
  age_s?: number;
  retry_after_s?: number;
};

export interface OnlineSubscribers {
  ids: ReadonlySet<string>;
  fans: readonly OnlineFan[];
  hasMore: boolean;
  partial?: boolean;
  refreshing?: boolean;
  ageS?: number;
}

type OnlineQueryData = (OnlineSubscribers | { ids?: undefined; fans?: undefined }) & { retryMs?: number };

export const ONLINE_REFETCH_MS = 120_000;
export const ONLINE_DOT_FRESH_MS = 5 * 60_000;
export const ONLINE_READS_IN_FLIGHT = 4;

export const onlineSubscribersKey = (accountId: string | null) => ["of-online-subscribers", accountId] as const;

let inFlight = 0;
const waiting: (() => void)[] = [];
const queued = new Set<unknown>();

async function takeSlot(ctx: QueryFunctionContext): Promise<void> {
  if (inFlight < ONLINE_READS_IN_FLIGHT) {
    inFlight++;
    return;
  }
  const { signal, queryKey } = ctx;
  queued.add(queryKey[1]);
  try {
    await new Promise<void>((resolve, reject) => {
      const go = () => {
        signal.removeEventListener("abort", drop);
        resolve();
      };
      const drop = () => {
        waiting.splice(waiting.indexOf(go), 1);
        reject(signal.reason);
      };
      if (signal.aborted) return reject(signal.reason);
      waiting.push(go);
      signal.addEventListener("abort", drop, { once: true });
    });
  } finally {
    queued.delete(queryKey[1]);
  }
}

export function cancelQueuedOnlineReads(qc: QueryClient) {
  if (queued.size === 0) return;
  void qc.cancelQueries({ predicate: (q) => q.queryKey[0] === "of-online-subscribers" && queued.has(q.queryKey[1]) });
}

function releaseSlot() {
  const next = waiting.shift();
  if (next) next();
  else inFlight--;
}

function onlineSubscribersQuery(accountId: string | null, refetchInterval?: number) {
  return queryOptions({
    queryKey: onlineSubscribersKey(accountId),
    queryFn: accountId ? async (ctx): Promise<OnlineQueryData> => {
      await takeSlot(ctx);
      let resp: OnlineIdsResp | undefined;
      try {
        resp = await relay.get<OnlineIdsResp>("/api/of/v2/subscribers/online-ids", { accountId, priority: "background" });
      } finally {
        releaseSlot();
      }
      const retryMs = resp?.retry_after_s == null ? undefined : resp.retry_after_s * 1000;
      if (resp?.pending) return { retryMs };
      const ids = (resp?.ids ?? []).map(String);
      const fans = resp?.fans?.map((f) => ({ ...f, id: String(f.id) })) ?? ids.map((id) => ({ id }));
      return {
        ids: new Set(ids), fans, hasMore: !!(resp?.capped || resp?.partial), retryMs,
        partial: !!resp?.partial, refreshing: !!resp?.refreshing, ageS: resp?.stale ? resp.age_s ?? 0 : undefined,
      };
    } : skipToken,
    staleTime: ONLINE_REFETCH_MS - 10_000,
    // eslint-disable-next-line local/no-fixed-polling -- caller's rate; OF online status has no relay event
    refetchInterval: (q) => q.state.data?.retryMs ?? refetchInterval,
    retry: false,
  });
}

function useSupportedOnlineQuery(accountId: string | null, refetchInterval?: number) {
  const supported = useCanOrFallback(accountId, "online_subscribers");
  return onlineSubscribersQuery(supported ? accountId : null, refetchInterval);
}

export function useOnlineSubscribers(accountId: string | null, refetchInterval?: number) {
  const query = useQuery(useSupportedOnlineQuery(accountId, refetchInterval));
  const roster = pickRoster(query);
  return { roster, ids: roster?.ids, isError: query.isError };
}

export function useOnlineFanMembership(accountId: string | null, fanId: string | null): boolean {
  const options = useSupportedOnlineQuery(fanId === null ? null : accountId);
  const select = useCallback(
    (data: OnlineQueryData) => (fanId !== null && data.ids?.has(fanId) ? (data.ageS ?? 0) * 1000 : null),
    [fanId],
  );
  const q = useQuery({ ...options, enabled: false, select });
  const listedAgoMs = q.isError ? null : q.data ?? null;
  return useBefore(listedAgoMs === null ? 0 : q.dataUpdatedAt - listedAgoMs + ONLINE_DOT_FRESH_MS);
}

function useBefore(until: number): boolean {
  const [, expire] = useReducer((n: number) => n + 1, 0);
  const left = until - Date.now();
  useEffect(() => {
    const ms = until - Date.now();
    if (ms <= 0) return;
    const t = setTimeout(expire, ms);
    return () => clearTimeout(t);
  }, [until]);
  return left > 0;
}

export interface OnlineRoster {
  accountId: string;
  roster: OnlineSubscribers | undefined;
  isError: boolean;
  isFetching: boolean;
  refetch: () => unknown;
}

export function useOnlineRosters(accountIds: readonly string[]): OnlineRoster[] {
  const rows = useAccountRows();
  const fallback = useFallbackPlatform();
  const supported = useMemo(() => accountIds.filter(
    (aid) => canOrFallback(findAccountRow(rows, aid), fallback, "online_subscribers"),
  ), [accountIds, rows, fallback]);
  const results = useQueries({ queries: supported.map((aid) => onlineSubscribersQuery(aid)) });
  return supported.map((accountId, i) => ({
    accountId,
    roster: pickRoster(results[i]),
    isError: results[i].isError,
    isFetching: results[i].isFetching,
    refetch: results[i].refetch,
  }));
}

function pickRoster({ data, isError }: { data?: OnlineQueryData; isError: boolean }): OnlineSubscribers | undefined {
  return !isError && data?.ids ? data : undefined;
}

export function onlineCountLabel(d: OnlineSubscribers): string {
  return `${d.ids.size}${d.hasMore ? "+" : ""}`;
}
