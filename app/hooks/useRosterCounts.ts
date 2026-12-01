"use client";


import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { eventBus, ssePoll } from "@/lib/events";
import { relay } from "@/lib/relay";
import { mergeRosterCounts } from "@/lib/cellMerges";
import { cellMode } from "@/lib/cellFlag";
import { perCreatorCell } from "@/lib/cellMap";
import { missingCells, type Merged } from "@/lib/relayParts";
import { useOptionalUser } from "@/contexts/UserContext";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { chatterAccountsQuery, chatterSeedRows } from "@/lib/chatterAccounts";
import { useCreatorFreshnessState } from "@/hooks/useCreatorFreshness";
import { redCircle, shownUnread } from "@/components/chat/redCircle";
import type { SeedRow } from "@/lib/creatorFreshness";

export interface RosterCount {
  unread: number;
  owe_reply: number;
}

export interface RosterCountsResp {
  counts: Record<string, RosterCount>;
  now?: number;
}

type RosterCountsCache = Merged<RosterCountsResp>;

const EMPTY: Record<string, RosterCount> = {};

export function rosterCountsKey(principalId: string): readonly [string, string] {
  return ["roster-counts", principalId] as const;
}

const rosterPollNeeded = (rows: readonly SeedRow[]) =>
  rows.some((r) => r.freshness?.values.unread_total == null);

function useRosterPollNeeded(chatterOnly: boolean, userId: string | undefined): boolean {
  const owner = useQuery({ ...ownerAccountsQuery(userId), enabled: false, select: (d) => rosterPollNeeded(d.accounts) });
  const chatter = useQuery({
    ...chatterAccountsQuery, enabled: false, select: (d) => rosterPollNeeded(chatterSeedRows(d)),
  });
  return (chatterOnly ? chatter.data : owner.data) ?? true;
}

export function useRosterCounts(): Record<string, RosterCount> {
  const { counts } = useRosterCountsRead();
  const freshness = useCreatorFreshnessState();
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
    return display;
  }, [counts, freshness, reachable]);
}

export function useRosterCountsRead() {
  const user = useOptionalUser()?.user;
  const chatter = useOptionalChatter()?.chatter;
  const principalId = usePrincipalId();
  const poll = useRosterPollNeeded(!user && !!chatter, user?.user_id);

  const q = useQuery<RosterCountsCache>({
    queryKey: rosterCountsKey(principalId),
    queryFn: async () => {
      const path = "/admin/accounts/roster-counts";
      if (!cellMode()) return { value: await relay.get<RosterCountsResp>(path), missing: [] };
      const parts = await perCreatorCell((cellId) => relay.get<RosterCountsResp>(path, { cellId }));
      return {
        value: mergeRosterCounts(parts.flatMap((part) => part.ok ? [part.value] : [])),
        missing: missingCells(parts),
      };
    },
    enabled: !!user || !!chatter,
    refetchInterval: poll ? ssePoll(5 * 60_000, 60_000) : false,
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  });

  const missing = q.data?.missing ?? [];
  const counts = q.data?.value.counts ?? EMPTY;
  const cells = cellMode();
  const settled = cells
    ? !!q.data && !q.isError && missing.length === 0
    : !q.isPending || q.fetchStatus === "idle";
  const known = useCallback((id: string) => settled || (cells && !q.isError && counts[id] != null),
    [settled, cells, q.isError, counts]);
  return { counts, settled, missing, known };
}

const inFlightRefresh = new Map<string, Promise<void>>();

export function resetRosterCountsModuleState() {
  inFlightRefresh.clear();
}

export interface RosterCountActions {
  refreshOne: (accountId: string) => Promise<void>;
}

export function useRosterCountActions(): RosterCountActions {
  const qc = useQueryClient();
  const principalId = usePrincipalId();

  const refreshOne = useCallback<RosterCountActions["refreshOne"]>(
    async (accountId) => {
      if (!accountId) return;
      const cacheKey = `${principalId}:${accountId}`;
      const pending = inFlightRefresh.get(cacheKey);
      if (pending) return pending;
      const run = (async () => {
        // A full read in flight may have been served before the bust: cancel so it cannot land after it.
        const queryKey = rosterCountsKey(principalId);
        await qc.cancelQueries({ queryKey });
        try {
          const resp = await relay.get<RosterCountsResp>(
            `/admin/accounts/roster-counts?bust=${encodeURIComponent(accountId)}`, { cellAccountId: accountId },
          );
          const fresh = resp?.counts?.[accountId];
          if (fresh) {
            qc.setQueryData<RosterCountsCache>(queryKey, (old) => {
              if (!old && cellMode()) return undefined;
              return {
                value: { ...old?.value, counts: { ...old?.value.counts, [accountId]: fresh } },
                missing: old?.missing ?? [],
              };
            });
          }
        } catch {
        } finally {
          if (cellMode() && !qc.getQueryData(queryKey)) void qc.invalidateQueries({ queryKey });
        }
      })();
      inFlightRefresh.set(cacheKey, run);
      try {
        await run;
      } finally {
        inFlightRefresh.delete(cacheKey);
      }
    },
    [qc, principalId],
  );

  return { refreshOne };
}
