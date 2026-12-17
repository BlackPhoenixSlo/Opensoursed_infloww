"use client";


import { useCallback, useEffect, useMemo, useState } from "react";

import { useAccounts, useUngroupedPlatformAccounts } from "@/hooks/useAccounts";
import { useUnreadTotalSlots } from "@/hooks/useCreatorFreshness";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { useEffectiveInbox, useStoredInboxPicks } from "@/hooks/useInboxPickGate";
import { useRosterCountsRead } from "@/hooks/useRosterCounts";
import { useRosterBumps } from "@/hooks/useRosterBumps";
import { cellMode } from "@/lib/cellFlag";
import { eventBus } from "@/lib/events";
import type { AccountMeta } from "@/lib/relay";
import { createKeyedStorage } from "@/lib/storageSync";
import { amberCircle, type AmberCircle } from "./amberCircle";
import { CREATOR_SORT_LABEL } from "./creatorSort";
import { badgeSource, inboxPicks, pendingIn } from "./inboxBadges";
import type { RowsPref } from "./stripLayout";
import { redCircle, shownUnread, withBumps, type RedCircle } from "./redCircle";
import { watchMark, type WatchMark } from "./watchMark";

export type CreatorTabsStore = {
  open: AccountMeta[];
  closed: AccountMeta[];
  ready: boolean;
  close: (id: string) => void;
  reopen: (id: string) => void;
  reorder: (ids: string[]) => void;
  sort: CreatorSort;
  setSort: (sort: CreatorSort) => void;
};

export type CreatorSort = "custom" | "unread" | "az" | "za";

const SORTS = Object.keys(CREATOR_SORT_LABEL) as CreatorSort[];


export function sortTabs(open: AccountMeta[], sort: CreatorSort, unreadOf: (id: string) => number): AccountMeta[] {
  if (sort === "custom") return open;
  const name = (a: AccountMeta) => a.nickname || a.id;
  const out = open.slice();
  if (sort === "unread") out.sort((a, b) => unreadOf(b.id) - unreadOf(a.id));
  else out.sort((a, b) => (sort === "az" ? 1 : -1) * name(a).localeCompare(name(b), undefined, { sensitivity: "base" }));
  return out;
}

export const STREAM_REOPEN_GRACE_MS = 5_000;

function useRelayReachable(): boolean {
  const [up, setUp] = useState(true);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const off = eventBus.onStateChange((next) => {
      clearTimeout(timer);
      if (next) setUp(true);
      else timer = setTimeout(() => setUp(false), STREAM_REOPEN_GRACE_MS);
    });
    return () => { clearTimeout(timer); off(); };
  }, []);
  return up;
}

export function useShownCreatorTabs(store: CreatorTabsStore): {
  open: AccountMeta[]; circles: Record<string, RedCircle>; ambers: Record<string, AmberCircle>;
  marks: Record<string, WatchMark>; known: boolean; missing: string[];
} {
  const { counts, watch, now, settled, missing, known, bumpSince } = useRosterCountsRead();
  const slots = useUnreadTotalSlots();
  const bumps = useRosterBumps();
  const reachable = useRelayReachable();
  const { open, closed, sort, ready } = store;
  const ids = useMemo(() => [...open, ...closed].map((a) => a.id), [open, closed]);
  const stored = useStoredInboxPicks();
  const pickedIds = useMemo(() => ids.filter((id) => Object.hasOwn(stored, id)), [ids, stored]);
  const { scope } = useEffectiveInbox(pickedIds);
  const picks = useMemo(() => inboxPicks(scope.models), [scope.models]);
  const sources = useMemo(() => Object.fromEntries(ids.map((id) => [id, badgeSource(slots[id], counts[id], picks[id])])),
    [ids, slots, counts, picks]);
  const circles = useMemo(() => Object.fromEntries(ids.map((id) => {
    const src = sources[id];
    const bumped = pendingIn(bumps.pending[id], bumpSince(id), src.picked ? (fan) => scope.of?.(id, fan) ?? true : null);
    const unread = src.count?.unread ?? undefined;
    return [id, withBumps(redCircle(src.slot, reachable, unread, known(id) && (!src.picked || unread !== undefined)), bumped)];
  })), [ids, sources, reachable, known, bumps, bumpSince, scope]);
  const ambers = useMemo(() => Object.fromEntries(ids.map((id) => [
    id, amberCircle(sources[id].slot, circles[id].kind, sources[id].count?.owe_reply),
  ])), [ids, sources, circles]);
  const marks = useMemo(() => Object.fromEntries(open.map((a) => [a.id, watchMark(watch[a.id], now)])), [open, watch, now]);
  const shown = useMemo(() => sortTabs(open, sort, (id) => shownUnread(circles[id])), [open, sort, circles]);
  return { open: shown, circles, ambers, marks, missing, known: ready && (sort !== "unread" || settled) };
}

type SavedTabs = { order: string[]; closed: string[]; sort?: CreatorSort; oneRow?: true; twoRows?: true };

const KEY_PREFIX = "chatterly:creator-tabs:v1:";
const EVENT = "chatterly-creator-tabs-change";
const DEFAULT_TABS: SavedTabs = { order: [], closed: [] };
const creatorTabsStore = createKeyedStorage(EVENT);


function isIdList(v: unknown): v is string[] {
  return Array.isArray(v) && v.every((id) => typeof id === "string");
}

function isSavedTabs(v: unknown): v is SavedTabs {
  if (typeof v !== "object" || v === null) return false;
  const { order, closed, sort, oneRow, twoRows } = v as Record<string, unknown>;
  return isIdList(order) && isIdList(closed) && (sort === undefined || SORTS.includes(sort as CreatorSort))
    && (oneRow === undefined || oneRow === true) && (twoRows === undefined || twoRows === true);
}

function parseSavedTabs(raw: string | null): SavedTabs {
  if (raw === null) return DEFAULT_TABS;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return DEFAULT_TABS;
  }
  return isSavedTabs(parsed) ? parsed : DEFAULT_TABS;
}

function inSavedOrder(creators: AccountMeta[], order: string[]): AccountMeta[] {
  const live = new Map(creators.map((a) => [a.id, a]));
  const placed = new Set<string>();
  const out: AccountMeta[] = [];
  for (const id of [...order, ...creators.map((a) => a.id)]) {
    const account = live.get(id);
    if (account === undefined || placed.has(id)) continue;
    placed.add(id);
    out.push(account);
  }
  return out;
}

function useSavedTabs() {
  const employeeKey = useEmployeeKey();
  const storageKey = employeeKey === null ? null : `${KEY_PREFIX}${employeeKey}`;

  const raw = creatorTabsStore.useRaw(storageKey);
  const saved = useMemo(() => parseSavedTabs(raw), [raw]);

  const update = useCallback((change: (prev: SavedTabs) => SavedTabs) => {
    if (storageKey === null) return;
    const prev = parseSavedTabs(creatorTabsStore.read(storageKey));
    const next = change(prev);
    if (next !== prev) creatorTabsStore.write(storageKey, JSON.stringify(next));
  }, [storageKey]);

  return { saved, update, storageKey };
}

export function useTwoRows() {
  const { saved, update } = useSavedTabs();
  const setTwoRows = useCallback((on: boolean) => {
    update(({ oneRow: _one, twoRows: _two, ...rest }) => (on ? { ...rest, twoRows: true } : { ...rest, oneRow: true }));
  }, [update]);
  const pref: RowsPref = saved.oneRow ? "one" : saved.twoRows ? "two" : "auto";
  return { pref, setTwoRows };
}

export function useCreatorSort(): { sort: CreatorSort; setSort: (sort: CreatorSort) => void; ready: boolean } {
  const { saved, update, storageKey } = useSavedTabs();
  const setSort = useCallback((sort: CreatorSort) => {
    update(({ sort: _sort, ...rest }) => (sort === "custom" ? rest : { ...rest, sort }));
  }, [update]);
  return { sort: saved.sort ?? "custom", setSort, ready: storageKey !== null };
}

export function useCreatorTabs(): CreatorTabsStore {
  const accountsSettled = !useAccounts().isPending;
  const creators = useUngroupedPlatformAccounts(cellMode());
  const { saved, update, storageKey } = useSavedTabs();
  const { sort, setSort } = useCreatorSort();

  // Read from query status, not data: a chatter session has data while still pending.
  const ready = accountsSettled && storageKey !== null;

  const close = useCallback((id: string) => {
    update((prev) => ({ ...prev, closed: [...prev.closed.filter((c) => c !== id), id] }));
  }, [update]);
  const reopen = useCallback((id: string) => {
    update((prev) => prev.closed.includes(id) ? { ...prev, closed: prev.closed.filter((c) => c !== id) } : prev);
  }, [update]);

  const reorder = useCallback((ids: string[]) => {
    const moved = new Set(ids);
    update(({ sort: _sort, ...rest }) => {
      const full = [...new Set([...rest.order, ...creators.map((a) => a.id)])];
      let next = 0;
      return { ...rest, order: full.map((id) => (moved.has(id) ? ids[next++] : id)) };
    });
  }, [update, creators]);

  const { open, closed } = useMemo(() => {
    if (storageKey === null) return { open: [], closed: [] };
    const ordered = inSavedOrder(creators, saved.order);
    const closedIds = new Set(saved.closed);
    return {
      open: ordered.filter((a) => !closedIds.has(a.id)),
      closed: ordered.filter((a) => closedIds.has(a.id)),
    };
  }, [storageKey, creators, saved]);
  return {
    open, closed, ready, close, reopen, reorder, sort, setSort,
  };
}
