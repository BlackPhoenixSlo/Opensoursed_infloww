"use client";


import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { eventBus } from "@/lib/events";
import { relay } from "@/lib/relay";
import { mergeRosterCounts } from "@/lib/rosterMerge";
import { cellMode } from "@/lib/cellFlag";
import { perCreatorCell } from "@/lib/cellMap";
import { missingCells, type Merged } from "@/lib/cellRelays";
import { useOptionalUser } from "@/contexts/UserContext";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { useCreatorFreshnessState } from "@/hooks/useCreatorFreshness";
import { redCircle, shownUnread } from "@/components/chat/redCircle";
import { dispatchRosterBumps, useRosterBumps } from "@/hooks/useRosterBumps";
import { pendingCount } from "@/hooks/rosterBumps";

export interface RosterCount {
  unread: number;
  owe_reply: number;
}

export interface CreatorWatch {
  state: "open" | "badges" | "none";
  waiting_since?: number;
  no_chatter?: boolean;
}

export interface RosterCountsResp {
  counts: Record<string, RosterCount>;
  now?: number;
  watch?: Record<string, CreatorWatch>;
}

// sinceOf: when the read behind each answered count started; a +1 received before it is already in that count.
type RosterCountsCache = Merged<RosterCountsResp> & { started?: number; sinceOf?: Record<string, number> };

let fetchSeq = 0;

const startedAt = (counts: Record<string, RosterCount> | undefined, since: number) =>
  Object.fromEntries(Object.keys(counts ?? {}).map((id) => [id, since]));

const EMPTY: Record<string, RosterCount> = {};
const NO_WATCH: Record<string, CreatorWatch> = {};

export function rosterCountsKey(principalId: string): readonly [string, string] {
  return ["roster-counts", principalId] as const;
}

export const ROSTER_POLL_MS = 30_000;

export function useRosterCounts(): Record<string, RosterCount> {
  const { counts, bumpSince } = useRosterCountsRead();
  const freshness = useCreatorFreshnessState();
  const bumps = useRosterBumps();
  const [reachable, setReachable] = useState(() => eventBus.isConnected());
  useEffect(() => eventBus.onStateChange(setReachable), []);
  return useMemo(() => {
    if (!reachable) return counts;
    const display = { ...counts };
    for (const [id, snapshot] of Object.entries(freshness)) {
      const slot = snapshot.values.unread_total;
      if (!slot) continue;
      const fallback = counts[id];
      const unread = shownUnread(redCircle(slot, true, fallback?.unread, true));
      display[id] = { unread, owe_reply: slot.amber ?? fallback?.owe_reply ?? 0 };
    }
    for (const id of Object.keys(bumps.pending)) {
      const n = pendingCount(bumps, id, bumpSince(id));
      if (n) display[id] = { unread: (display[id]?.unread ?? 0) + n, owe_reply: display[id]?.owe_reply ?? 0 };
    }
    return display;
  }, [counts, freshness, bumps, bumpSince, reachable]);
}

export function useRosterCountsRead() {
  const user = useOptionalUser()?.user;
  const chatter = useOptionalChatter()?.chatter;
  const principalId = usePrincipalId();
  const qc = useQueryClient();

  const q = useQuery<RosterCountsCache>({
    queryKey: rosterCountsKey(principalId),
    queryFn: async () => {
      const path = "/admin/accounts/roster-counts";
      const started = ++fetchSeq;
      const since = Date.now();
      if (!cellMode()) {
        const value = await relay.get<RosterCountsResp>(path);
        return { value, missing: [], started, sinceOf: startedAt(value?.counts, since) };
      }
      const parts = await perCreatorCell((cellId) => relay.get<RosterCountsResp>(path, { cellId }));
      const value = mergeRosterCounts(parts.flatMap((part) => part.ok ? [part.value] : []));
      return { value, missing: missingCells(parts), started, sinceOf: startedAt(value.counts, since) };
    },
    enabled: !!user || !!chatter,
    // eslint-disable-next-line local/no-fixed-polling -- owner 2026-12-06: fixed 30 s baseline; the Relay serves it from held data, no OF call
    refetchInterval: ROSTER_POLL_MS,
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  });

  const missing = q.data?.missing ?? [];
  const counts = q.data?.value.counts ?? EMPTY;
  const watch = q.data?.value.watch ?? NO_WATCH;
  const now = q.data?.value.now;
  const sinceOf = q.data?.sinceOf;
  const bumpSince = useCallback((id: string) => sinceOf?.[id] ?? -Infinity, [sinceOf]);
  useEffect(() => {
    for (const [id, at] of Object.entries(sinceOf ?? {})) dispatchRosterBumps(qc, { type: "settled", accountIds: [id], since: at });
  }, [qc, sinceOf]);
  const cells = cellMode();
  const settled = cells
    ? !!q.data && !q.isError && missing.length === 0
    : !q.isPending || q.fetchStatus === "idle";
  const known = useCallback((id: string) => settled || (cells && !q.isError && counts[id] != null),
    [settled, cells, q.isError, counts]);
  return { counts, watch, now, settled, missing, known, bumpSince };
}

const inFlightRefresh = new Map<string, Promise<void>>();
const queuedRefresh = new Map<string, Promise<void>>();

export function resetRosterCountsModuleState() {
  inFlightRefresh.clear();
  queuedRefresh.clear();
}

export interface RosterCountActions {
  refreshOne: (accountId: string, opts?: { fallbackToAll?: boolean; queue?: boolean }) => Promise<void>;
}

function fetchSettled(qc: QueryClient, queryKey: readonly unknown[]): Promise<void> {
  const query = qc.getQueryCache().find({ queryKey, exact: true });
  if (query?.state.fetchStatus !== "fetching") return Promise.resolve();
  return new Promise((resolve) => {
    const off = qc.getQueryCache().subscribe(() => {
      if (query.state.fetchStatus === "fetching") return;
      off();
      resolve();
    });
  });
}

export function useRosterCountActions(): RosterCountActions {
  const qc = useQueryClient();
  const principalId = usePrincipalId();

  const refreshOne: RosterCountActions["refreshOne"] = useCallback<RosterCountActions["refreshOne"]>(
    async (accountId, opts = {}): Promise<void> => {
      if (!accountId) return;
      const { fallbackToAll = true, queue = false } = opts;
      const cacheKey = `${principalId}:${accountId}`;
      const pending = inFlightRefresh.get(cacheKey);
      if (pending && !queue) return pending;
      if (pending) {
        const again: Promise<void> = queuedRefresh.get(cacheKey) ?? pending.then(() => {
          queuedRefresh.delete(cacheKey);
          return refreshOne(accountId, opts);
        });
        queuedRefresh.set(cacheKey, again);
        return again;
      }
      const queryKey = rosterCountsKey(principalId);
      const merge = (fresh: RosterCount, started: number, since: number) => qc.setQueryData<RosterCountsCache>(queryKey, (old) => {
        if (!old) return undefined;
        if (queue && (old.started ?? 0) > started) return undefined;
        return {
          ...old,
          value: { ...old.value, counts: { ...old.value.counts, [accountId]: fresh } },
          missing: old.missing ?? [],
          sinceOf: { ...old.sinceOf, [accountId]: since },
        };
      });
      const run = (async () => {
        const started = ++fetchSeq;
        // A full read in flight may have been served before the bust: cancel so it cannot land after it.
        if (!queue && qc.getQueryData(queryKey)) await qc.cancelQueries({ queryKey });
        try {
          const since = Date.now();
          const resp = await relay.get<RosterCountsResp>(
            `/admin/accounts/roster-counts?bust=${encodeURIComponent(accountId)}`, { cellAccountId: accountId },
          );
          const fresh = resp?.counts?.[accountId];
          if (fresh) {
            merge(fresh, started, since);
            if (queue || !qc.getQueryData(queryKey)) {
              void fetchSettled(qc, queryKey).then(() => merge(fresh, started, since));
            }
          }
        } catch {
        } finally {
          if (fallbackToAll && !qc.getQueryData(queryKey)) void qc.invalidateQueries({ queryKey });
        }
      })().finally(() => inFlightRefresh.delete(cacheKey));
      inFlightRefresh.set(cacheKey, run);
      return run;
    },
    [qc, principalId],
  );

  return { refreshOne };
}
