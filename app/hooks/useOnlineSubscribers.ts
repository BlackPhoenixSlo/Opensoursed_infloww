"use client";


import { useCallback, useEffect, useMemo, useReducer } from "react";
import { queryOptions, skipToken, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";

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
  partial: boolean;
  refreshing: boolean;
  writtenAt: number;
}

type OnlineQueryData = (OnlineSubscribers | { ids?: undefined; fans?: undefined }) & { retryMs?: number };

export const ONLINE_REFETCH_MS = 120_000;
export const ONLINE_ROSTER_MAX_AGE_MS = 20 * 60_000;
export const ONLINE_DOT_FRESH_MS = 5 * 60_000;
export const ONLINE_READS_IN_FLIGHT = 4;

export const onlineSubscribersKey = (accountId: string | null) => ["of-online-subscribers", accountId] as const;

let inFlight = 0;
const waiting: (() => void)[] = [];
async function takeSlot(signal: AbortSignal): Promise<void> {
  signal.throwIfAborted();
  if (inFlight < ONLINE_READS_IN_FLIGHT) {
    inFlight++;
    return;
  }
  await new Promise<void>((resolve, reject) => {
    const go = () => {
      signal.removeEventListener("abort", drop);
      resolve();
    };
    const drop = () => {
      waiting.splice(waiting.indexOf(go), 1);
      reject(signal.reason);
    };
    waiting.push(go);
    signal.addEventListener("abort", drop, { once: true });
  });
}

function releaseSlot() {
  const next = waiting.shift();
  if (next) next();
  else inFlight--;
}

function onlineSubscribersQuery(accountId: string | null, refetchInterval?: number) {
  return queryOptions({
    queryKey: onlineSubscribersKey(accountId),
    queryFn: accountId ? async ({ signal }): Promise<OnlineQueryData> => {
      await takeSlot(signal);
      let resp: OnlineIdsResp | undefined;
      try {
        signal.throwIfAborted();
        resp = await relay.get<OnlineIdsResp>("/api/of/v2/subscribers/online-ids", { accountId, priority: "background" }, signal);
      } finally {
        releaseSlot();
      }
      const retryMs = resp?.retry_after_s == null ? undefined : resp.retry_after_s * 1000;
      if (resp?.pending) return { retryMs };
      const age = resp?.age_s;
      if (age === undefined || !Number.isFinite(age) || age < 0) {
        throw new Error("Online roster reply has no valid age");
      }
      const writtenAt = Date.now() - age * 1000;
      const ids = (resp?.ids ?? []).map(String);
      const fans = resp?.fans?.map((f) => ({ ...f, id: String(f.id) })) ?? ids.map((id) => ({ id }));
      return {
        ids: new Set(ids), fans, hasMore: !!resp?.capped, retryMs,
        partial: !!resp?.partial, refreshing: !!resp?.refreshing, writtenAt,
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
    (data: OnlineQueryData) => (fanId !== null && data.ids?.has(fanId) ? data.writtenAt : null),
    [fanId],
  );
  const q = useQuery({ ...options, enabled: false, select });
  const writtenAt = q.isError ? null : q.data ?? null;
  return useBefore(writtenAt === null ? 0 : onlineDotFreshUntil(writtenAt));
}

export function onlineDotFreshUntil(writtenAt: number): number {
  return writtenAt + ONLINE_DOT_FRESH_MS;
}

function useBefore(until: number): boolean {
  useWakeAt(until > Date.now() ? until : null);
  return Date.now() < until;
}

export function useWakeAt(until: number | null): void {
  const [, wake] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    if (until === null) return;
    const t = setTimeout(wake, Math.max(0, Math.ceil(until - Date.now())));
    return () => clearTimeout(t);
  }, [until]);
}

export function onlineRosterExpiresAt(writtenAt: number): number {
  return writtenAt + ONLINE_ROSTER_MAX_AGE_MS;
}

export interface OnlineRoster {
  accountId: string;
  roster: OnlineSubscribers | undefined;
  isError: boolean;
  isFetching: boolean;
  refetch: () => unknown;
}

export function useOnlineCapableIds(accountIds: readonly string[]): string[] {
  const rows = useAccountRows();
  const fallback = useFallbackPlatform();
  return useMemo(() => accountIds.filter(
    (aid) => canOrFallback(findAccountRow(rows, aid), fallback, "online_subscribers"),
  ), [accountIds, rows, fallback]);
}

export function useOnlineRosters(accountIds: readonly string[], now = Date.now()): OnlineRoster[] {
  const supported = useOnlineCapableIds(accountIds);
  const qc = useQueryClient();
  const combine = useCallback((results: readonly {
    data?: OnlineQueryData;
    isError: boolean;
    isFetching: boolean;
    refetch: () => unknown;
  }[]): OnlineRoster[] => supported.map((accountId, i) => {
    const { isError, isFetching, refetch } = results[i];
    return { accountId, roster: pickRoster(results[i]), isError, isFetching, refetch };
  }), [supported]);
  const results = useQueries({
    queries: supported.map((aid) => onlineSubscribersQuery(aid, ONLINE_REFETCH_MS)),
    combine,
  });
  useEffect(() => () => {
    queueMicrotask(() => {
      for (const accountId of supported) {
        void qc.cancelQueries({ queryKey: onlineSubscribersKey(accountId), exact: true, predicate: (q) => !q.isActive() });
      }
    });
  }, [qc, supported]);
  const firstLiveExpiry = results.reduce((first, { roster }) => {
    const expiry = roster && onlineRosterExpiresAt(roster.writtenAt);
    return expiry !== undefined && expiry > now ? Math.min(first, expiry) : first;
  }, Infinity);
  return useMemo(() => results.map((result) =>
    result.roster && onlineRosterExpiresAt(result.roster.writtenAt) < firstLiveExpiry
      ? { ...result, roster: undefined }
      : result
  ), [results, firstLiveExpiry]);
}

function pickRoster({ data, isError }: { data?: OnlineQueryData; isError: boolean }): OnlineSubscribers | undefined {
  return !isError && data?.ids ? data : undefined;
}

export function onlineCountLabel(d: OnlineSubscribers): string {
  return `${d.ids.size}${d.hasMore || d.partial ? "+" : ""}`;
}
