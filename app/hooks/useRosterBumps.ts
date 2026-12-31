"use client";

import { useCallback, useMemo, useSyncExternalStore } from "react";
import { hashKey, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { EMPTY_BUMPS, rosterBumpsReducer, type Action, type RosterBumps } from "@/hooks/rosterBumps";
import { scheduleStoreNotify } from "@/lib/frameNotify";

export const ROSTER_BUMPS_KEY = ["roster-bumps"] as const;
const HASH = hashKey(ROSTER_BUMPS_KEY);

export function dispatchRosterBumps(qc: QueryClient, action: Action): void {
  const held = qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY) ?? EMPTY_BUMPS;
  const next = rosterBumpsReducer(held, action);
  if (next === held) return;
  qc.getQueryCache().build(qc, qc.defaultQueryOptions({ queryKey: ROSTER_BUMPS_KEY, gcTime: Infinity }));
  qc.setQueryData(ROSTER_BUMPS_KEY, next);
}

export function useRosterBumps(): Pick<RosterBumps, "pending"> {
  const qc = useQueryClient();
  const subscribe = useCallback((onChange: () => void) =>
    qc.getQueryCache().subscribe((ev) => {
      if (ev.query.queryHash === HASH) scheduleStoreNotify(onChange);
    }), [qc]);
  const snapshot = () => (qc.getQueryCache().get<RosterBumps>(HASH)?.state.data ?? EMPTY_BUMPS).pending;
  const pending = useSyncExternalStore(subscribe, snapshot, () => EMPTY_BUMPS.pending);
  return useMemo(() => ({ pending }), [pending]);
}
