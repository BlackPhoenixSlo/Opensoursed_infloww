"use client";

import { useCallback, useSyncExternalStore } from "react";
import { hashKey, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { EMPTY_BUMPS, rosterBumpsReducer, type Action, type RosterBumps } from "@/hooks/rosterBumps";
import { eventBus } from "@/lib/events";
import { scheduleStoreNotify } from "@/lib/frameNotify";

export const ROSTER_BUMPS_KEY = ["roster-bumps"] as const;
const HASH = hashKey(ROSTER_BUMPS_KEY);
const pendingBumps = new WeakMap<QueryClient, RosterBumps>();
const activeBumpClients = new Set<QueryClient>();
let bumpFlusherBound = false;

function flushPendingBumps(): void {
  if (!activeBumpClients.size) return;
  const clients = [...activeBumpClients];
  activeBumpClients.clear();
  for (const qc of clients) {
    const next = pendingBumps.get(qc);
    pendingBumps.delete(qc);
    if (!next) continue;
    try {
      qc.getQueryCache().build(qc, qc.defaultQueryOptions({ queryKey: ROSTER_BUMPS_KEY, gcTime: Infinity }));
      qc.setQueryData(ROSTER_BUMPS_KEY, next);
    } catch (err) {
      console.error("[roster-bumps] flush failed", err);
    }
  }
}

export function dispatchRosterBumps(qc: QueryClient, action: Action): void {
  const held = pendingBumps.get(qc) ?? qc.getQueryData<RosterBumps>(ROSTER_BUMPS_KEY) ?? EMPTY_BUMPS;
  const next = rosterBumpsReducer(held, action);
  if (next === held) return;
  if (eventBus?.inBatch?.() && eventBus?.onBatchEnd) {
    if (!bumpFlusherBound) {
      bumpFlusherBound = true;
      eventBus.onBatchEnd(flushPendingBumps);
    }
    pendingBumps.set(qc, next);
    activeBumpClients.add(qc);
    return;
  }
  qc.getQueryCache().build(qc, qc.defaultQueryOptions({ queryKey: ROSTER_BUMPS_KEY, gcTime: Infinity }));
  qc.setQueryData(ROSTER_BUMPS_KEY, next);
}

export function useRosterBumps(): RosterBumps {
  const qc = useQueryClient();
  const subscribe = useCallback((onChange: () => void) =>
    qc.getQueryCache().subscribe((ev) => {
      if (ev.query.queryHash === HASH) scheduleStoreNotify(onChange);
    }), [qc]);
  const snapshot = () => qc.getQueryCache().get<RosterBumps>(HASH)?.state.data ?? EMPTY_BUMPS;
  return useSyncExternalStore(subscribe, snapshot, () => EMPTY_BUMPS);
}
