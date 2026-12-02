"use client";


import { useMemo } from "react";
import { queryOptions, skipToken, useQueries, useQuery } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import { relay } from "@/lib/relay";

export type OnlineIdsResp = { ids?: string[]; capped?: boolean };

export interface OnlineSubscribers {
  ids: ReadonlySet<string>;
  hasMore: boolean;
}

export const ONLINE_REFETCH_MS = 60_000;

export const onlineSubscribersKey = (accountId: string | null) => ["of-online-subscribers", accountId] as const;

function onlineSubscribersQuery(accountId: string | null, refetchInterval?: number) {
  return queryOptions({
    queryKey: onlineSubscribersKey(accountId),
    queryFn: accountId ? async (): Promise<OnlineSubscribers> => {
      const resp = await relay.get<OnlineIdsResp>("/api/of/v2/subscribers/online-ids", { accountId, priority: "background" });
      return { ids: new Set((resp?.ids ?? []).map(String)), hasMore: !!resp?.capped };
    } : skipToken,
    staleTime: 45_000,
    // eslint-disable-next-line local/no-fixed-polling -- caller's rate; OF online status has no relay event
    refetchInterval,
    retry: false,
  });
}

export function useOnlineSubscribers(accountId: string | null, refetchInterval?: number) {
  return useQuery(onlineSubscribersQuery(accountId, refetchInterval));
}

export function useIsOnOnlineList(accountId: string | null, fanId: FanId | null | undefined): boolean {
  const id = fanId == null ? null : String(fanId);
  const q = useQuery({
    ...onlineSubscribersQuery(id == null ? null : accountId, ONLINE_REFETCH_MS),
    select: (d: OnlineSubscribers) => id != null && d.ids.has(id),
  });
  return q.data ?? false;
}

export function useOnlineIdsByAccount(accountIds: readonly string[]): ReadonlyMap<string, ReadonlySet<string>> {
  const lists = useQueries({
    queries: accountIds.map((aid) => onlineSubscribersQuery(aid, ONLINE_REFETCH_MS)),
    combine: pickIds,
  });
  return useMemo(() => {
    const out = new Map<string, ReadonlySet<string>>();
    lists.forEach((ids, i) => { if (ids) out.set(accountIds[i], ids); });
    return out;
  }, [lists, accountIds]);
}

const pickIds = (rs: { data?: OnlineSubscribers }[]) => rs.map((r) => r.data?.ids);

export function onlineCountLabel(d: OnlineSubscribers): string {
  return `${d.ids.size}${d.hasMore ? "+" : ""}`;
}
