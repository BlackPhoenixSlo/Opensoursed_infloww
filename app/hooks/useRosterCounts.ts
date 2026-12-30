"use client";


import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { eventBus } from "@/lib/events";
import { relay } from "@/lib/relay";
import { keepCounts, keepFullAi, mergeRosterCounts, type CountsByCell, type FullAiByCell } from "@/lib/rosterMerge";
import { ROSTER_COUNTS_PATH } from "@/lib/bootPaths";
import { cellMode } from "@/lib/cellFlag";
import { perCreatorCell } from "@/lib/cellMap";
import { dropInline } from "@/lib/inlineBoot";
import { missingCells, type Merged } from "@/lib/cellRelays";
import { useOptionalUser } from "@/contexts/UserContext";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { useUnreadTotalSlots } from "@/hooks/useCreatorFreshness";
import { redCircle, shownUnread } from "@/components/chat/redCircle";
import { watchMark } from "@/components/chat/watchMark";
import { dispatchRosterBumps, ROSTER_BUMPS_KEY, useRosterBumps } from "@/hooks/useRosterBumps";
import { pendingCount, type RosterBumps } from "@/hooks/rosterBumps";

export const TAB_KEYS = ["priority", "who_tipped", "pinned", "unread_tips"] as const;
export type TabKey = (typeof TAB_KEYS)[number];
export type TabCounts = Partial<Record<TabKey, number>>;

export interface InboxCount {
  unread: number;
  owe_reply: number;
  tabs?: TabCounts;
}

export interface RosterCount extends InboxCount {
  tabs_short?: boolean;
  groups?: Record<string, GroupCount>;
}

export type GroupCount = { unread: number | null; owe_reply: number | null; tabs?: TabCounts };

export interface CreatorWatch {
  state: "open" | "badges" | "none";
  waiting_since?: number;
  no_chatter?: boolean;
}

export interface RosterCountsResp {
  counts: Record<string, RosterCount>;
  now?: number;
  watch?: Record<string, CreatorWatch>;
  full_ai?: string[];
}

// sinceOf: when the read behind each answered count started; a +1 received before it is already in that count.
type RosterCountsCache = Merged<RosterCountsResp> & {
  started?: number; sinceOf?: Record<string, number>; fullAiByCell?: FullAiByCell; countsByCell?: CountsByCell;
};

let fetchSeq = 0;

const startedAt = (counts: Record<string, RosterCount> | undefined, since: number) =>
  Object.fromEntries(Object.keys(counts ?? {}).map((id) => [id, since]));

const EMPTY: Record<string, RosterCount> = {};
const NO_WATCH: Record<string, CreatorWatch> = {};
const EMPTY_MISSING: string[] = [];
const EMPTY_FULL_AI: ReadonlySet<string> = new Set();

function sameCounts(a: Record<string, RosterCount>, b: Record<string, RosterCount>): boolean {
  const ka = Object.keys(a);
  if (ka.length !== Object.keys(b).length) return false;
  return ka.every((k) => {
    const x = a[k];
    const y = b[k];
    return !!y && x.unread === y.unread && x.owe_reply === y.owe_reply && sameTabs(x.tabs, y.tabs)
      && !!x.tabs_short === !!y.tabs_short && sameGroups(x.groups, y.groups);
  });
}

function sameTabs(a: TabCounts | undefined, b: TabCounts | undefined): boolean {
  return a === b || TAB_KEYS.every((k) => a?.[k] === b?.[k]);
}

function sameGroups(a: RosterCount["groups"], b: RosterCount["groups"]): boolean {
  if (a === b) return true;
  if (!a || !b || Object.keys(a).length !== Object.keys(b).length) return false;
  return Object.entries(a).every(([g, x]) => b[g]?.unread === x.unread && b[g]?.owe_reply === x.owe_reply && sameTabs(x.tabs, b[g]?.tabs));
}

function sameWatch(
  a: Record<string, CreatorWatch> | undefined,
  nowA: number | undefined,
  b: Record<string, CreatorWatch> | undefined,
  nowB: number | undefined,
): boolean {
  const wa = a ?? NO_WATCH;
  const wb = b ?? NO_WATCH;
  const ka = Object.keys(wa);
  if (ka.length !== Object.keys(wb).length) return false;
  return ka.every((k) => {
    const x = wa[k];
    const y = wb[k];
    if (!y || x.state !== y.state || x.waiting_since !== y.waiting_since || !!x.no_chatter !== !!y.no_chatter) return false;
    const ma = watchMark(x, nowA);
    const mb = watchMark(y, nowB);
    return ma.nobody === mb.nobody && ma.noChatter === mb.noChatter;
  });
}

function sameMissing(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

function sameKeys(a: Record<string, unknown> | undefined, b: Record<string, unknown>): boolean {
  if (!a) return false;
  const ka = Object.keys(a);
  return ka.length === Object.keys(b).length && ka.every((k) => k in b);
}

export function rosterCountsKey(principalId: string): readonly [string, string] {
  return ["roster-counts", principalId] as const;
}

export function dropUntakenInlineCounts(qc: QueryClient): void {
  const taken = qc.getQueryCache().findAll({ queryKey: ["roster-counts"] })
    .some((q) => q.state.data !== undefined || q.state.fetchStatus === "fetching");
  if (!taken) dropInline(ROSTER_COUNTS_PATH);
}

export const ROSTER_POLL_MS = 30_000;

const POLLED = {
  // eslint-disable-next-line local/no-fixed-polling -- owner 2026-12-06: fixed 30 s baseline; the Relay serves it from held data, no OF call
  refetchInterval: ROSTER_POLL_MS,
  staleTime: 30_000,
  refetchOnWindowFocus: false,
} as const;

export function useRosterCounts(): Record<string, RosterCount> {
  const { counts, bumpSince } = useRosterCountsRead();
  const slots = useUnreadTotalSlots();
  const bumps = useRosterBumps();
  const [reachable, setReachable] = useState(() => eventBus.isConnected());
  useEffect(() => eventBus.onStateChange(setReachable), []);
  return useMemo(() => {
    if (!reachable) return counts;
    const display = { ...counts };
    for (const [id, slot] of Object.entries(slots)) {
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
  }, [counts, slots, bumps, bumpSince, reachable]);
}

function rosterCountsQueryOptions(qc: QueryClient, principalId: string) {
  const queryKey = rosterCountsKey(principalId);
  return {
    queryKey,
    queryFn: async (): Promise<RosterCountsCache> => {
      const path = "/admin/accounts/roster-counts";
      const started = ++fetchSeq;
      const since = Date.now();
      let value: RosterCountsResp;
      let missing: string[];
      let reads: { cell: string; full_ai?: string[]; counts?: Record<string, RosterCount> }[];
      if (!cellMode()) {
        value = await relay.get<RosterCountsResp>(path);
        missing = EMPTY_MISSING;
        reads = [{ cell: "", full_ai: value?.full_ai, counts: value?.counts ?? EMPTY }];
      } else {
        const parts = await perCreatorCell((cellId, s) => relay.get<RosterCountsResp>(path, { cellId }, s));
        value = mergeRosterCounts(parts.flatMap((part) => part.ok ? [part.value] : []));
        missing = missingCells(parts);
        reads = parts.map((p) => ({
          cell: p.cell ?? "", full_ai: p.ok ? p.value?.full_ai : undefined, counts: p.ok ? p.value?.counts ?? EMPTY : undefined,
        }));
      }
      const prev = qc.getQueryData<RosterCountsCache>(queryKey);
      const { byCell: fullAiByCell, full_ai: fullAi } = keepFullAi(reads, prev?.fullAiByCell);
      if (value && fullAi) value = { ...value, full_ai: fullAi };
      const { byCell: countsByCell, kept } = keepCounts(reads, prev?.countsByCell, prev?.value.counts);
      let sinceOf = startedAt(value?.counts, since);
      if (value && Object.keys(kept).length) {
        const keptSince = Object.fromEntries(Object.keys(kept).flatMap((id) => prev?.sinceOf?.[id] == null ? [] : [[id, prev.sinceOf[id]]]));
        sinceOf = { ...keptSince, ...sinceOf };
        value = { ...value, counts: { ...kept, ...value.counts } };
      }
      const bumps = qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY);
      const hasPendingBumps = !!bumps && Object.keys(bumps.pending).length > 0;
      if (
        prev
        && !hasPendingBumps
        && inFlightRefresh.size === 0
        && queuedRefresh.size === 0
        && sameKeys(prev.sinceOf, value?.counts ?? EMPTY)
        && sameCounts(prev.value.counts, value?.counts ?? EMPTY)
        && sameWatch(prev.value.watch, prev.value.now, value?.watch, value?.now)
        && sameMissing(prev.missing, missing)
        && JSON.stringify(prev.fullAiByCell ?? {}) === JSON.stringify(fullAiByCell)
      ) {
        return prev;
      }
      return { value, missing, started, sinceOf, fullAiByCell, countsByCell };
    },
  };
}

function usePolledRosterCounts() {
  const qc = useQueryClient();
  const user = useOptionalUser()?.user;
  const chatter = useOptionalChatter()?.chatter;
  const enabled = !!user || !!chatter;
  const q = useQuery<RosterCountsCache>({ ...rosterCountsQueryOptions(qc, usePrincipalId()), ...POLLED, enabled });
  return { qc, enabled, q };
}

export function useHeldRosterCounts(): { counts: Record<string, RosterCount>; pending: boolean } {
  const { enabled, q } = usePolledRosterCounts();
  return { counts: q.data?.value.counts ?? EMPTY, pending: enabled && q.isPending };
}

export function useFullAiAccounts(): ReadonlySet<string> {
  const qc = useQueryClient();
  const q = useQuery<RosterCountsCache>({ ...rosterCountsQueryOptions(qc, usePrincipalId()), enabled: false });
  const list = q.data?.value.full_ai;
  return useMemo(() => list?.length ? new Set(list) : EMPTY_FULL_AI, [list]);
}

export function useRosterCountsRead() {
  const { qc, enabled, q } = usePolledRosterCounts();

  const missing = q.data?.missing ?? EMPTY_MISSING;
  const counts = q.data?.value.counts ?? EMPTY;
  const watch = q.data?.value.watch ?? NO_WATCH;
  const now = q.data?.value.now;
  const sinceOf = q.data?.sinceOf;
  const bumpSince = useCallback((id: string) => sinceOf?.[id] ?? -Infinity, [sinceOf]);
  useEffect(() => {
    if (!sinceOf) return;
    const byAt = new Map<number, string[]>();
    for (const [id, at] of Object.entries(sinceOf)) {
      let list = byAt.get(at);
      if (!list) byAt.set(at, (list = []));
      list.push(id);
    }
    for (const [at, accountIds] of byAt) dispatchRosterBumps(qc, { type: "settled", accountIds, since: at });
  }, [qc, sinceOf]);
  const cells = cellMode();
  const settled = cells
    ? !!q.data && !q.isError && missing.length === 0
    : !q.isPending || !enabled;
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
        dropUntakenInlineCounts(qc);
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
