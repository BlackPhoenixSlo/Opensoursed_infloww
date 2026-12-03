"use client";


import { useCallback, useMemo } from "react";
import { queryOptions, skipToken, useQueries, useQuery } from "@tanstack/react-query";

import { useFallbackPlatform } from "@/lib/platform";
import { findAccountRow, useAccountRows } from "@/hooks/useAccountRow";
import { canOrFallback, useCanOrFallback } from "@/hooks/useCan";
import { relay } from "@/lib/relay";

export type OnlineIdsResp = { ids?: string[]; capped?: boolean; pending?: boolean; stale?: boolean; retry_after_s?: number };

export interface OnlineSubscribers {
  ids: ReadonlySet<string>;
  hasMore: boolean;
}

type OnlineQueryData = (OnlineSubscribers | { ids?: undefined }) & { retryMs?: number };

export const ONLINE_REFETCH_MS = 120_000;

export const onlineSubscribersKey = (accountId: string | null) => ["of-online-subscribers", accountId] as const;

function onlineSubscribersQuery(accountId: string | null, refetchInterval?: number) {
  return queryOptions({
    queryKey: onlineSubscribersKey(accountId),
    queryFn: accountId ? async (): Promise<OnlineQueryData> => {
      const resp = await relay.get<OnlineIdsResp>("/api/of/v2/subscribers/online-ids", { accountId, priority: "background" });
      const retryMs = resp?.retry_after_s == null ? undefined : resp.retry_after_s * 1000;
      if (resp?.pending || (resp?.stale && retryMs == null)) return { retryMs };
      return { ids: new Set((resp?.ids ?? []).map(String)), hasMore: !!resp?.capped, retryMs };
    } : skipToken,
    staleTime: ONLINE_REFETCH_MS - 10_000,
    // eslint-disable-next-line local/no-fixed-polling -- caller's rate; OF online status has no relay event
    refetchInterval: (q) => q.state.data?.retryMs ?? refetchInterval,
    retry: false,
  });
}

function useSupportedOnlineQuery(accountId: string | null, refetchInterval = ONLINE_REFETCH_MS) {
  const supported = useCanOrFallback(accountId, "online_subscribers");
  return onlineSubscribersQuery(supported ? accountId : null, refetchInterval);
}

export function useOnlineSubscribers(accountId: string | null, refetchInterval = ONLINE_REFETCH_MS) {
  const query = useQuery(useSupportedOnlineQuery(accountId, refetchInterval));
  const roster = pickRoster(query);
  return { roster, ids: roster?.ids, isError: query.isError };
}

export function useOnlineFanMembership(accountId: string | null, fanId: string | null): boolean {
  const options = useSupportedOnlineQuery(fanId === null ? null : accountId);
  const select = useCallback((data: OnlineQueryData) => fanId !== null && !!data.ids?.has(fanId), [fanId]);
  const { data, isError } = useQuery({ ...options, select });
  return !isError && data === true;
}

export function useOnlineIdsByAccount(accountIds: readonly string[]) {
  const rows = useAccountRows();
  const fallback = useFallbackPlatform();
  const supported = useMemo(() => accountIds.filter(
    (aid) => canOrFallback(findAccountRow(rows, aid), fallback, "online_subscribers"),
  ), [accountIds, rows, fallback]);

  const lists = useQueries({
    queries: supported.map((aid) => onlineSubscribersQuery(aid, ONLINE_REFETCH_MS)),
    combine: pickIds,
  });
  return useMemo(() => {
    const out = new Map<string, ReadonlySet<string>>();
    lists.forEach((ids, i) => { if (ids) out.set(supported[i], ids); });
    return { byAccount: out, unavailable: out.size < supported.length };
  }, [lists, supported]);
}

function pickRoster({ data, isError }: { data?: OnlineQueryData; isError: boolean }): OnlineSubscribers | undefined {
  return !isError && data?.ids ? data : undefined;
}

const pickIds = (rs: Parameters<typeof pickRoster>[0][]) => rs.map((r) => pickRoster(r)?.ids);

export function onlineCountLabel(d: OnlineSubscribers): string {
  return `${d.ids.size}${d.hasMore ? "+" : ""}`;
}
