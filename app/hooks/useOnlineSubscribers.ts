"use client";


import { useCallback, useEffect, useMemo, useReducer, useSyncExternalStore } from "react";
import { queryOptions, skipToken, useQueries, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { useFallbackPlatform } from "@/lib/platform";
import { useAccountRows } from "@/hooks/useAccountRow";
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
    gcTime: ONLINE_ROSTER_MAX_AGE_MS,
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
  const supported = useCanOrFallback(accountId, "online_subscribers");
  const store = membershipStore(useQueryClient());
  const aid = supported && fanId !== null ? accountId : null;
  const subscribe = useCallback(
    (listener: () => void) => (aid === null || fanId === null ? () => {} : store.subscribe(aid, fanId, listener)),
    [store, aid, fanId],
  );
  const getSnapshot = () => aid !== null && fanId !== null && store.isOnline(aid, fanId);
  return useSyncExternalStore(subscribe, getSnapshot, () => false);
}

export function onlineDotFreshUntil(writtenAt: number): number {
  return writtenAt + ONLINE_DOT_FRESH_MS;
}

interface OnlineMembershipStore {
  subscribe(accountId: string, fanId: string, listener: () => void): () => void;
  isOnline(accountId: string, fanId: string): boolean;
}

const membershipStores = new WeakMap<QueryClient, OnlineMembershipStore>();

function membershipStore(qc: QueryClient): OnlineMembershipStore {
  let store = membershipStores.get(qc);
  if (!store) membershipStores.set(qc, store = createMembershipStore(qc));
  return store;
}

const NO_IDS: ReadonlySet<string> = new Set();

function createMembershipStore(qc: QueryClient): OnlineMembershipStore {
  const subs = new Map<string, Map<string, Set<() => void>>>();
  const online = new Map<string, ReadonlySet<string>>();
  const timers = new Map<string, { at: number; t: ReturnType<typeof setTimeout> }>();
  let total = 0;
  let detach: (() => void) | null = null;

  const roster = (accountId: string) => {
    const q = qc.getQueryCache().find<OnlineQueryData>({ queryKey: onlineSubscribersKey(accountId), exact: true });
    const data = q?.state.data;
    if (!q || q.state.status === "error" || !data?.ids) return null;
    const until = onlineDotFreshUntil(data.writtenAt);
    return Date.now() < until ? { ids: data.ids, until } : null;
  };

  const clearTimer = (accountId: string) => {
    const timer = timers.get(accountId);
    if (timer) clearTimeout(timer.t);
    timers.delete(accountId);
  };

  const refresh = (accountId: string) => {
    const fans = subs.get(accountId);
    if (!fans) return;
    const live = roster(accountId);
    const next = live?.ids ?? NO_IDS;
    const prev = online.get(accountId) ?? NO_IDS;
    online.set(accountId, next);
    if (!live) clearTimer(accountId);
    else if (timers.get(accountId)?.at !== live.until) {
      clearTimer(accountId);
      timers.set(accountId, {
        at: live.until,
        t: setTimeout(() => { timers.delete(accountId); refresh(accountId); }, Math.ceil(live.until - Date.now())),
      });
    }
    for (const [fanId, listeners] of fans) {
      if (prev.has(fanId) !== next.has(fanId)) for (const l of listeners) l();
    }
  };

  return {
    isOnline: (accountId, fanId) => (online.get(accountId) ?? roster(accountId)?.ids)?.has(fanId) ?? false,
    subscribe(accountId, fanId, listener) {
      if (total++ === 0) {
        detach = qc.getQueryCache().subscribe(({ type, query }) => {
          const [kind, aid] = query.queryKey;
          if (kind === "of-online-subscribers" && typeof aid === "string" && (type === "added" || type === "removed" || type === "updated")) {
            refresh(aid);
          }
        });
      }
      let fans = subs.get(accountId);
      const firstForAccount = !fans;
      if (!fans) subs.set(accountId, fans = new Map());
      let listeners = fans.get(fanId);
      if (!listeners) fans.set(fanId, listeners = new Set());
      listeners.add(listener);
      if (firstForAccount) refresh(accountId);
      return () => {
        listeners.delete(listener);
        if (!listeners.size) fans.delete(fanId);
        if (!fans.size) {
          subs.delete(accountId);
          online.delete(accountId);
          clearTimer(accountId);
        }
        if (--total === 0) {
          detach?.();
          detach = null;
          for (const aid of [...timers.keys()]) clearTimer(aid);
        }
      };
    },
  };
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
    (aid) => canOrFallback(rows(aid), fallback, "online_subscribers"),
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

export function onlineRostersLabel(rosters: readonly OnlineRoster[], now: number): string | null {
  const loaded = rosters.flatMap((r) => (r.roster ? [r.roster] : []));
  if (loaded.length === 0) return null;
  const n = loaded.reduce((sum, d) => sum + d.ids.size, 0);
  const more = loaded.length < rosters.length || loaded.some((d) => d.hasMore || d.partial);
  const minutes = Math.floor((now - Math.min(...loaded.map((d) => d.writtenAt))) / 60_000);
  return `${n}${more ? "+" : ""} online ${minutes < 1 ? "now" : `· updated ${minutes} min ago`}`;
}
