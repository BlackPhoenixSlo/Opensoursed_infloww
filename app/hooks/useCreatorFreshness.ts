"use client";


import { useCallback, useRef, useSyncExternalStore } from "react";
import { hashKey, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { usePrincipalId } from "@/hooks/useEmployeeKey";
import * as ageClock from "@/lib/ageClock";
import { eventBus } from "@/lib/events";
import { scheduleStoreNotify } from "@/lib/frameNotify";
import { heldTotal } from "@/components/chat/unreadBadge";
import {
  creatorFreshnessReducer, EMPTY_FRESHNESS, of, type Action, type CreatorFreshnessState, type FreshnessValues,
  type HeldFreshness,
} from "@/lib/creatorFreshness";

export const creatorFreshnessKey = (principalId: string) => ["creator-freshness", principalId] as const;

const pendingFreshness = new WeakMap<QueryClient, Map<string, CreatorFreshnessState>>();
const activeFreshnessClients = new Set<QueryClient>();
let freshnessFlusherBound = false;

function flushPendingFreshness(): void {
  if (!activeFreshnessClients.size) return;
  const clients = [...activeFreshnessClients];
  activeFreshnessClients.clear();
  for (const qc of clients) {
    const byPrincipal = pendingFreshness.get(qc);
    pendingFreshness.delete(qc);
    if (!byPrincipal) continue;
    for (const [principalId, next] of byPrincipal) {
      const queryKey = creatorFreshnessKey(principalId);
      try {
        qc.getQueryCache().build(qc, qc.defaultQueryOptions({ queryKey, gcTime: Infinity }));
        qc.setQueryData(queryKey, next);
      } catch (err) {
        console.error("[creator-freshness] flush failed", err);
      }
    }
  }
}

export function readCreatorFreshness(qc: QueryClient, principalId: string): CreatorFreshnessState | undefined {
  return pendingFreshness.get(qc)?.get(principalId) ?? qc.getQueryData<CreatorFreshnessState>(creatorFreshnessKey(principalId));
}

export function dispatchCreatorFreshness(qc: QueryClient, principalId: string, action: Action): void {
  const queryKey = creatorFreshnessKey(principalId);
  const held = readCreatorFreshness(qc, principalId) ?? EMPTY_FRESHNESS;
  const next = creatorFreshnessReducer(held, action);
  if (next === held) return;
  if (eventBus?.inBatch?.() && eventBus?.onBatchEnd) {
    if (!freshnessFlusherBound) {
      freshnessFlusherBound = true;
      eventBus.onBatchEnd(flushPendingFreshness);
    }
    let byPrincipal = pendingFreshness.get(qc);
    if (!byPrincipal) pendingFreshness.set(qc, (byPrincipal = new Map()));
    byPrincipal.set(principalId, next);
    activeFreshnessClients.add(qc);
    return;
  }
  // gcTime Infinity: nothing observes the entry, and a collected store would forget a newer event.
  qc.getQueryCache().build(qc, qc.defaultQueryOptions({ queryKey, gcTime: Infinity }));
  qc.setQueryData(queryKey, next);
}

type HashListeners = Map<string, Set<() => void>>;
type Dispatcher = {
  byHash: HashListeners;
  dirty: Set<string>;
  batchDirty: Set<string>;
  off: (() => void) | null;
  offBatch: (() => void) | null;
  offVis: (() => void) | null;
};
const dispatchers = new WeakMap<QueryClient, Dispatcher>();

function subscribeHash(qc: QueryClient, hash: string, onChange: () => void): () => void {
  let d = dispatchers.get(qc);
  if (!d) {
    d = { byHash: new Map(), dirty: new Set(), batchDirty: new Set(), off: null, offBatch: null, offVis: null };
    dispatchers.set(qc, d);
  }
  const { byHash, dirty, batchDirty } = d;
  if (!d.offBatch && eventBus?.onBatchEnd) {
    d.offBatch = eventBus.onBatchEnd(() => {
      if (batchDirty.size === 0) return;
      const hashes = [...batchDirty];
      batchDirty.clear();
      for (const h of hashes) byHash.get(h)?.forEach((l) => scheduleStoreNotify(l));
    });
  }
  if (!d.off) {
    d.off = qc.getQueryCache().subscribe((ev) => {
      const qh = ev.query.queryHash;
      if (!byHash.has(qh)) return;
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        dirty.add(qh);
        return;
      }
      if (eventBus?.inBatch?.() && d.offBatch) {
        batchDirty.add(qh);
        return;
      }
      byHash.get(qh)?.forEach((l) => scheduleStoreNotify(l));
    });
  }
  if (!d.offVis && typeof document !== "undefined") {
    const onVis = () => {
      if (document.visibilityState === "hidden" || dirty.size === 0) return;
      const hashes = [...dirty];
      dirty.clear();
      for (const h of hashes) byHash.get(h)?.forEach((l) => scheduleStoreNotify(l));
    };
    document.addEventListener("visibilitychange", onVis);
    d.offVis = () => document.removeEventListener("visibilitychange", onVis);
  }
  let set = byHash.get(hash);
  if (!set) byHash.set(hash, (set = new Set()));
  const own = () => onChange();
  set.add(own);
  return () => {
    set.delete(own);
    if (set.size === 0 && byHash.get(hash) === set) {
      byHash.delete(hash);
      dirty.delete(hash);
      batchDirty.delete(hash);
    }
    if (byHash.size === 0) {
      d.off?.();
      d.off = null;
      d.offBatch?.();
      d.offBatch = null;
      d.offVis?.();
      d.offVis = null;
      dirty.clear();
      batchDirty.clear();
    }
  };
}

export function useFreshnessSelect<T>(
  select: (state: CreatorFreshnessState | undefined) => T,
  { same = Object.is, clock = false, server }: { same?: (a: T, b: T) => boolean; clock?: boolean; server: T },
): T {
  const qc = useQueryClient();
  const queryKey = creatorFreshnessKey(usePrincipalId());
  const hash = hashKey(queryKey);
  const subscribe = useCallback((onChange: () => void) => {
    const offStore = subscribeHash(qc, hash, onChange);
    const offClock = clock ? ageClock.subscribe(onChange) : () => {};
    return () => { offStore(); offClock(); };
  }, [qc, hash, clock]);
  const last = useRef<{ v: T } | null>(null);
  const snapshot = () => {
    const next = select(qc.getQueryCache().get<CreatorFreshnessState>(hash)?.state.data);
    if (!last.current || !same(last.current.v, next)) last.current = { v: next };
    return last.current.v;
  };
  return useSyncExternalStore(subscribe, snapshot, () => server);
}

export function useCreatorFreshnessState(): CreatorFreshnessState {
  return useFreshnessSelect((s) => s ?? EMPTY_FRESHNESS, { server: EMPTY_FRESHNESS });
}

export function useCreatorFreshness(accountId: string | null | undefined): HeldFreshness | null {
  return useFreshnessSelect((s) => (accountId && s ? of(s, accountId) : null), { server: null });
}

type UnreadSlot = FreshnessValues["unread_total"];
const EMPTY_SLOTS: Readonly<Record<string, UnreadSlot>> = {};

function sameUnreadSlot(a: UnreadSlot, b: UnreadSlot): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.n === b.n && a.grey === b.grey && ("amber" in a) === ("amber" in b) && a.amber === b.amber;
}

function sameUnreadSlots(a: Readonly<Record<string, UnreadSlot>>, b: Readonly<Record<string, UnreadSlot>>): boolean {
  if (a === b) return true;
  const ka = Object.keys(a);
  if (ka.length !== Object.keys(b).length) return false;
  return ka.every((k) => k in b && sameUnreadSlot(a[k], b[k]));
}

export function useUnreadTotalSlots(): Readonly<Record<string, UnreadSlot>> {
  return useFreshnessSelect((s) => {
    if (!s) return EMPTY_SLOTS;
    let out: Record<string, UnreadSlot> | null = null;
    for (const [id, snap] of Object.entries(s)) {
      const slot = snap.values.unread_total;
      if (slot === undefined) continue;
      (out ??= {})[id] = slot;
    }
    return out ?? EMPTY_SLOTS;
  }, { same: sameUnreadSlots, server: EMPTY_SLOTS });
}

function heldTotalN(s: CreatorFreshnessState, id: string): number | null {
  return heldTotal(s, id)?.n ?? null;
}

function sameHeldTotals(a: CreatorFreshnessState, b: CreatorFreshnessState): boolean {
  if (a === b) return true;
  const ka = Object.keys(a);
  const kb = Object.keys(b);
  if ((ka.length > 0) !== (kb.length > 0)) return false;
  for (const k of ka) if (heldTotalN(a, k) !== heldTotalN(b, k)) return false;
  for (const k of kb) if (!(k in a) && heldTotalN(b, k) !== null) return false;
  return true;
}

export function useUnreadBadgeFreshness(): CreatorFreshnessState {
  return useFreshnessSelect((s) => s ?? EMPTY_FRESHNESS, { same: sameHeldTotals, server: EMPTY_FRESHNESS });
}
