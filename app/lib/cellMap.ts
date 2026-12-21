"use client";

import type { Query } from "@tanstack/react-query";
import { useEffect, useMemo, useSyncExternalStore } from "react";

import { accountWaitKey, cellWaitKey, controlWatch, forgetControlWaits } from "@/lib/controlWait";
import { cellMode } from "@/lib/cellFlag";
import { accountPlatform } from "@/lib/platform";
import type { ListCaller } from "@/hooks/chatListLoadMore";
import { relay, RelayError, STALE_CELL_GEN_EVENT } from "@/lib/relay";
import { relaysOf, type RelayPart } from "@/lib/cellRelays";
import {
  CELL_DEADLINE_MS, CELL_PAINT_MS, cellsReducer, cellToken, followUps, greyAccounts, groupByCell, INITIAL_CELLS, inboxCauses,
  loadingAccounts, rereadingAccounts, type Action, type CellMap, type CellsState, type PlacedAccount,
} from "@/lib/cellInbox";
import {
  bannerOn, CELL_PROBE_MS, CELL_QUIET_MS, cellReadiness, CELLS_OK, cellUpdatingReducer, chipAccounts, cellVerdict, shownDown, type CellUpdating, type CellVerdict,
} from "@/lib/cellUpdating";
import type { WaitCause } from "@/lib/perfSpans";
import { heldAccounts, holdExpiry, holdReducer, inboxReads, INITIAL_HOLD, type HoldAction, type HoldState } from "@/lib/streamHold";
import { abortable } from "@/lib/screenBundle";

export { abortable };

// Never persisted: a revoke bumps grant_gen, and a stale copy would key the inbox to the pre-revoke cache.
let map: CellMap | null = null;
let flight: Promise<CellMap> | null = null;
const REFRESH_INTERVAL_MS = 1_000;
let refreshAfter = -Infinity;
let mapFreshUntil = -Infinity;
let staleBypassUsed = false;
const MAP_RETRY_MS = 10_000;
let mapRetry: ReturnType<typeof setTimeout> | undefined;
type Source = "inbox" | "roster" | "seed";
const initialSources: Record<Source, CellsState> = { inbox: INITIAL_CELLS, roster: INITIAL_CELLS, seed: INITIAL_CELLS };
let sources = { ...initialSources };
const inboxQueries = new Map<Query, CellsState>();
let hold: HoldState = INITIAL_HOLD;
let holdTimer: ReturnType<typeof setTimeout> | undefined;

function refreshOnStale(event: Event) {
  const reason = (event as CustomEvent).detail?.reason;
  if (reason) void refreshCellMap(reason === "stale").catch(() => {});
}
let grey: ReadonlySet<string> = new Set();
let loading: ReadonlySet<string> = new Set();
let sharedLoading: ReadonlySet<string> = new Set();
let sharedRereading: ReadonlySet<string> = new Set();
let sharedGrey: ReadonlySet<string> = new Set();
let upd: CellUpdating = CELLS_OK;
let shownUpd: CellUpdating = CELLS_OK;
let quiet: ReadonlySet<string> = new Set();
let anyDownAccounts: ReadonlySet<string> = new Set();
let downCells: readonly DownCell[] = [];
let mapGrey: readonly string[] = [];
let streamGrey: ReadonlySet<string> = new Set();
let reconnecting: ReadonlySet<string> = new Set();
let sharedCauses: ReadonlyMap<string, WaitCause> = new Map();
const listeners = new Set<() => void>();
const emit = () => { for (const l of listeners) l(); };
const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };
export const onCellMap = subscribe;

export function loadCellMap(): Promise<CellMap> {
  if (map) return Promise.resolve(map);
  return refreshCellMap();
}

export const CELL_FANOUT_TIMEOUT_MS = 8_000;

export function cellTimeoutSignal(outer: AbortSignal | undefined, ms: number): { signal: AbortSignal; clear: () => void; timedOut: () => boolean };
export function cellTimeoutSignal(outer: AbortSignal | undefined, ms: number | null | undefined): { signal: AbortSignal | undefined; clear: () => void; timedOut: () => boolean };
export function cellTimeoutSignal(
  outer: AbortSignal | undefined, ms: number | null | undefined,
): { signal: AbortSignal | undefined; clear: () => void; timedOut: () => boolean } {
  if (ms == null) return { signal: outer, clear: () => {}, timedOut: () => false };
  const ac = new AbortController();
  if (outer?.aborted) {
    ac.abort(outer.reason);
    return { signal: ac.signal, clear: () => {}, timedOut: () => false };
  }
  let late = false;
  const id = setTimeout(() => {
    late = true;
    ac.abort(new DOMException("The operation was aborted due to timeout", "TimeoutError"));
  }, ms);
  const onOuter = () => {
    clearTimeout(id);
    ac.abort(outer?.reason);
  };
  outer?.addEventListener("abort", onOuter, { once: true });
  return {
    signal: ac.signal,
    clear: () => {
      clearTimeout(id);
      outer?.removeEventListener("abort", onOuter);
    },
    timedOut: () => late,
  };
}

function paintTimer(ms = CELL_PAINT_MS) {
  return cellTimeoutSignal(undefined, ms);
}

export function refreshCellMap(stale = false): Promise<CellMap> {
  if (typeof window !== "undefined") window.addEventListener(STALE_CELL_GEN_EVENT, refreshOnStale);
  if (flight) return flight;
  const delay = refreshAfter - Date.now();
  const bypass = delay > 0 && stale && !staleBypassUsed;
  const read = () => {
    const t = paintTimer();
    return relay.get<CellMap>("/auth/cells", undefined, t.signal).finally(t.clear);
  };
  const start = () => {
    refreshAfter = Date.now() + REFRESH_INTERVAL_MS;
    staleBypassUsed = bypass;
    return read();
  };
  const response = delay > 0 && !bypass
    ? new Promise<void>((resolve) => setTimeout(resolve, delay)).then(() => {
      if (flight !== pending) throw new DOMException("Cell map forgotten", "AbortError");
      return start();
    })
    : start();
  const pending = response.then((m) => {
    if (flight !== pending) return m;
    if (!Array.isArray(m.accounts) || !Array.isArray(m.cells)) throw new Error("Invalid Cell map");
    if (!map || cellToken(map) !== cellToken(m)) {
      const sameActor = map?.actor === m.actor;
      const nextCells = new Set(m.accounts.map((a) => a.cell));
      sources = { ...initialSources };
      inboxQueries.clear();
      hold = { ...INITIAL_HOLD, downSince: hold.downSince };
      upd = cellUpdatingReducer(sameActor ? upd : CELLS_OK, { type: "cells", cells: m.accounts.map((a) => a.cell) });
      for (const [cell, t] of [...probes]) if (!sameActor || !nextCells.has(cell)) { clearTimeout(t); probes.delete(cell); }
      for (const cell of [...outages.keys()]) if (!sameActor || !nextCells.has(cell)) outages.delete(cell);
      for (const [cell, t] of [...quietTimers]) if (!sameActor || !nextCells.has(cell)) { clearTimeout(t); quietTimers.delete(cell); }
      for (const cell of [...downAt.keys()]) if (!sameActor || !nextCells.has(cell)) downAt.delete(cell);
      for (const cell of [...probeGaps.keys()]) if (!sameActor || !nextCells.has(cell)) probeGaps.delete(cell);
      doubts.clear();
      map = m;
      armFollowUps();
      wakeQuietWaiters();
    }
    mapGrey = [];
    mapFreshUntil = Date.now() + REFRESH_INTERVAL_MS;
    regrey();
    flight = null;
    emit();
    return map;
  }).catch((e: unknown) => {
    if (flight !== pending) throw e;
    flight = null;
    if (map && cellIsDown(e)) {
      mapFreshUntil = Date.now() + MAP_RETRY_MS;
      clearTimeout(mapRetry);
      mapRetry = setTimeout(() => void refreshCellMap().catch(() => {}), MAP_RETRY_MS);
      throw e;
    }
    mapFreshUntil = -Infinity;
    mapGrey = map?.accounts.map((a) => a.account_id) ?? [];
    if (regrey()) emit();
    throw e;
  });
  return flight = pending;
}

export function currentCellMap(): CellMap | null {
  return map;
}

export function forgetCellMap(): void {
  map = null;
  flight = null;
  clearTimeout(mapRetry);
  refreshAfter = -Infinity;
  mapFreshUntil = -Infinity;
  staleBypassUsed = false;
  if (typeof window !== "undefined") window.removeEventListener(STALE_CELL_GEN_EVENT, refreshOnStale);
  sources = { ...initialSources };
  hold = INITIAL_HOLD;
  clearTimeout(holdTimer);
  inboxQueries.clear();
  upd = CELLS_OK;
  for (const t of probes.values()) clearTimeout(t);
  probes.clear();
  outages.clear();
  clearQuiet();
  probeGaps.clear();
  probing.clear();
  doubts.clear();
  downCells = [];
  shownUpd = CELLS_OK;
  quiet = new Set();
  anyDownAccounts = new Set();
  grey = new Set();
  sharedGrey = new Set();
  loading = new Set();
  sharedLoading = new Set();
  sharedRereading = new Set();
  streamGrey = new Set();
  reconnecting = new Set();
  sharedCauses = new Map();
  mapGrey = [];
  bundleFlights.clear();
  firstPages.clear();
  forgetControlWaits();
  armFollowUps();
  emit();
}

export function useCellMap(): CellMap | null {
  const m = useSyncExternalStore(subscribe, () => map, () => null);
  useEffect(() => {
    if (cellMode() && !map) loadCellMap().catch(() => {});
  }, []);
  return m;
}

export function cellScopeToken(): string | null {
  return map ? cellToken(map) : null;
}

export interface DownCell { cell: string; accounts: readonly PlacedAccount[] }

function sameAccounts(a: ReadonlySet<string>, b: ReadonlySet<string>): boolean {
  return a.size === b.size && [...a].every((id) => b.has(id));
}

function sameCauses(a: ReadonlyMap<string, WaitCause>, b: ReadonlyMap<string, WaitCause>): boolean {
  return a.size === b.size && [...a].every(([id, cause]) => b.get(id) === cause);
}

function firstCause(
  mapIds: Iterable<string>, streamIds: Iterable<string>, inbox: ReadonlyMap<string, WaitCause>, rosterIds: Iterable<string>,
): Map<string, WaitCause> {
  const out = new Map<string, WaitCause>();
  const note = (ids: Iterable<string>, cause: WaitCause) => { for (const id of ids) if (!out.has(id)) out.set(id, cause); };
  note(mapIds, "map_failed");
  note(streamIds, "stream_down");
  for (const [id, cause] of inbox) if (!out.has(id)) out.set(id, cause);
  note(rosterIds, "roster");
  return out;
}

function queryCauses(shared: ReadonlyMap<string, WaitCause>, own: ReadonlyMap<string, WaitCause>): Map<string, WaitCause> {
  const root = [...shared].filter(([, cause]) => cause === "map_failed" || cause === "stream_down");
  return new Map([...shared, ...own, ...root]);
}

function regrey(): boolean {
  const inbox = [sources.inbox, ...inboxQueries.values()];
  const answered = new Set(inbox.flatMap((s) => Object.values(s.cells)).flatMap(Object.values).flatMap((cell) => cell.outcome === "ok" ? cell.accounts : []));
  const fallback = (select: (s: CellsState) => ReadonlySet<string>) =>
    [...select(sources.roster), ...select(sources.seed)].filter((id) => !answered.has(id));
  const now = Date.now();
  shownUpd = shownDown(upd);
  const down = chipAccounts(shownUpd, map?.accounts ?? []);
  const allDown = chipAccounts(upd, map?.accounts ?? []);
  const allDownKeys = new Set(allDown.flatMap((d) => d.accounts.map((a) => downKey(a.platform, a.account_id))));
  const anyDownChanged = !sameAccounts(allDownKeys, anyDownAccounts);
  if (anyDownChanged) anyDownAccounts = allDownKeys;
  const loudIds = new Set(down.flatMap((d) => d.accounts.map((a) => a.account_id)));
  const onDownCell = new Set(allDown.flatMap((d) => d.accounts.map((a) => a.account_id)));
  const q = new Set(allDown.flatMap((d) => d.accounts).filter((a) => !loudIds.has(a.account_id)).map((a) => a.account_id));
  const quietChanged = !sameAccounts(q, quiet);
  if (quietChanged) quiet = q;
  const loud = (ids: Iterable<string>) => [...ids].filter((id) => !q.has(id));
  const held = new Set([...heldAccounts(hold, now)].filter((id) => streamGrey.has(id) && !onDownCell.has(id)));
  const shared = new Set(loud([...greyAccounts(sources.inbox), ...fallback(greyAccounts), ...[...streamGrey].filter((id) => !held.has(id)), ...mapGrey]));
  const sharedChanged = !sameAccounts(shared, sharedGrey);
  if (sharedChanged) sharedGrey = shared;
  const g = new Set([...shared, ...loud([...inboxQueries.values()].flatMap((s) => [...greyAccounts(s)]))]);
  const downSame = down.length === downCells.length && down.every((d, i) =>
    d.cell === downCells[i].cell
    && d.accounts.length === downCells[i].accounts.length
    && d.accounts.every((a, j) =>
      a.account_id === downCells[i].accounts[j].account_id && a.platform === downCells[i].accounts[j].platform));
  if (!downSame) downCells = down;
  const sharedPending = new Set(loud([...loadingAccounts(sources.inbox), ...fallback(loadingAccounts)]).filter((id) => !shared.has(id)));
  const pending = new Set(loud([...sharedPending, ...[...inboxQueries.values()].flatMap((s) => [...loadingAccounts(s)])])
    .filter((id) => !g.has(id)));
  const sharedLoadingChanged = !sameAccounts(sharedPending, sharedLoading);
  const loadingChanged = !sameAccounts(pending, loading);
  const greyChanged = !sameAccounts(g, grey);
  const causes = firstCause(mapGrey, streamGrey, inboxCauses(sources.inbox), [...fallback(greyAccounts), ...fallback(loadingAccounts)]);
  const causesChanged = !sameCauses(causes, sharedCauses);
  if (causesChanged) sharedCauses = causes;
  const rereading = rereadingAccounts(sources.inbox);
  const rereadingChanged = !sameAccounts(rereading, sharedRereading);
  if (rereadingChanged) sharedRereading = rereading;
  if (sharedLoadingChanged) sharedLoading = sharedPending;
  if (loadingChanged) loading = pending;
  if (greyChanged) grey = g;
  const shown = new Set([...held].filter((id) => !g.has(id) && !pending.has(id)));
  const heldChanged = !sameAccounts(shown, reconnecting);
  if (heldChanged) reconnecting = shown;
  return anyDownChanged || quietChanged || heldChanged || !downSame || sharedChanged || greyChanged || sharedLoadingChanged || loadingChanged || causesChanged || rereadingChanged;
}

const upListeners = new Set<(cell: string) => void>();
const probes = new Map<string, ReturnType<typeof setTimeout>>();
const outages = new Map<string, number>();
const probing = new Set<string>();
const doubts = new Map<string, number>();
let doubtSeq = 0;
const probeGaps = new Map<string, number>();
const PROBE_MAX_MS = 10_000;
const downAt = new Map<string, number>();
const quietTimers = new Map<string, ReturnType<typeof setTimeout>>();
const quietWaiters = new Set<() => void>();
let quietMs = CELL_QUIET_MS;

export function setCellQuietMsForTests(ms: number): void {
  quietMs = ms;
}

function wakeQuietWaiters(): void {
  for (const fn of [...quietWaiters]) fn();
}

function clearQuiet(): void {
  for (const t of quietTimers.values()) clearTimeout(t);
  quietTimers.clear();
  downAt.clear();
  wakeQuietWaiters();
}

function cellForAccount(accountId: string, platform?: string | null): string | undefined {
  if (!map) return undefined;
  if (platform) {
    const key = downKey(platform, accountId);
    return map.accounts.find((a) => downKey(a.platform, a.account_id) === key)?.cell;
  }
  const hits = map.accounts.filter((a) => a.account_id === accountId);
  if (hits.length === 0) return undefined;
  const cells = new Set(hits.map((a) => a.cell));
  return cells.size === 1 ? hits[0].cell : undefined;
}

export function cellIsQuiet(cell: string): boolean {
  return upd.down.includes(cell) && !upd.loud.includes(cell);
}

export function cellQuietLeftMs(accountId: string, platform?: string | null): number {
  const cell = cellForAccount(accountId, platform);
  const since = cell === undefined ? undefined : downAt.get(cell);
  return since === undefined ? 0 : Math.max(0, since + quietMs - Date.now());
}

export function cellQuietWait(accountId: string, platform?: string | null, maxDeadline?: number): Promise<void> {
  const deadline = maxDeadline ?? Date.now() + quietMs;
  const remaining = () => Math.min(cellQuietLeftMs(accountId, platform), Math.max(0, deadline - Date.now()));
  if (remaining() <= 0) return Promise.resolve();
  return new Promise((resolve) => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stop = () => {
      clearTimeout(timer);
      quietWaiters.delete(check);
      resolve();
    };
    const check = () => {
      clearTimeout(timer);
      const left = remaining();
      if (left <= 0) return stop();
      timer = setTimeout(check, left);
    };
    quietWaiters.add(check);
    check();
  });
}
let outageSeq = 0;

export function onCellsUp(fn: (cell: string) => void): () => void {
  upListeners.add(fn);
  return () => { upListeners.delete(fn); };
}

function noteOutcome(cell: string, down: boolean, scope = cellScopeToken()): boolean {
  if (!map || scope !== cellToken(map)) return false;
  if (!down) doubts.delete(cell);
  const next = cellUpdatingReducer(upd, down ? { type: "down", cell, loud: quietMs <= 0 } : { type: "ready", cell });
  if (next === upd) return false;
  upd = next;
  if (down) {
    outages.set(cell, ++outageSeq);
    downAt.set(cell, Date.now());
    clearTimeout(quietTimers.get(cell));
    if (quietMs > 0) {
      quietTimers.set(cell, setTimeout(() => {
        quietTimers.delete(cell);
        const loud = cellUpdatingReducer(upd, { type: "loud", cell });
        if (loud !== upd) { upd = loud; if (regrey()) emit(); }
        wakeQuietWaiters();
      }, quietMs));
    }
    probeLater(cell);
  } else {
    outages.delete(cell);
    downAt.delete(cell);
    clearTimeout(quietTimers.get(cell));
    quietTimers.delete(cell);
    probeGaps.delete(cell);
    clearTimeout(probes.get(cell));
    probes.delete(cell);
    for (const source of Object.keys(sources) as Source[]) dispatch({ type: "up", scope: cellToken(map), cell }, source);
    for (const query of [...inboxQueries.keys()]) dispatch({ type: "up", scope: cellToken(map), cell }, "inbox", query);
  }
  if (regrey()) emit();
  if (!down) {
    wakeQuietWaiters();
    for (const fn of upListeners) fn(cell);
  }
  return true;
}

export function noteCellLive(cell: string, live: boolean): void {
  if (!map?.accounts.some((a) => a.cell === cell)) return;
  if (live) noteOutcome(cell, false);
  else void downIfNotLive(cell);
}

async function downIfNotLive(cell: string): Promise<void> {
  if (outages.has(cell) || doubts.has(cell)) return;
  const scope = cellScopeToken();
  const doubt = ++doubtSeq;
  doubts.set(cell, doubt);
  const { ready } = await cellReadiness(cell);
  if (doubts.get(cell) !== doubt) return;
  doubts.delete(cell);
  if (!ready) noteOutcome(cell, true, scope);
}

export const timedOut = (e: unknown) => (e as Error | null)?.name === "TimeoutError";

function noteVerdict(cell: string, verdict: CellVerdict, scope = cellScopeToken()): boolean {
  if (verdict === "down") return noteOutcome(cell, true, scope);
  if (verdict === "check" && scope === cellScopeToken()) void downIfNotLive(cell);
  return false;
}

export function noteAccountRead(accountId: string, error?: unknown, controlWait = false, platform?: string | null): void {
  const cell = cellForAccount(accountId, platform);
  if (!cell) return;
  const prev = hold;
  reduceHold(error === undefined ? { type: "read", ok: [accountId], failed: [] } : { type: "read", ok: [], failed: [accountId] });
  const ran = error === undefined ? noteOutcome(cell, false)
    : noteVerdict(cell, cellVerdict({ down: cellIsDown(error), timedOut: timedOut(error), controlWait }));
  if (!ran && hold !== prev && regrey()) emit();
}

function probeLater(cell: string, ms = CELL_PROBE_MS): void {
  if (typeof window === "undefined") return;
  clearTimeout(probes.get(cell));
  probes.set(cell, setTimeout(() => void probe(cell), ms));
}

async function probe(cell: string): Promise<void> {
  const outage = outages.get(cell);
  if (outage === undefined || probing.has(cell)) return;
  if (typeof document !== "undefined" && document.hidden) return probeLater(cell);
  const started = Date.now();
  probing.add(cell);
  let ready = false;
  try {
    ({ ready } = await cellReadiness(cell));
  } finally {
    probing.delete(cell);
  }
  if (ready && outages.get(cell) === outage) noteOutcome(cell, false);
  else if (outages.has(cell)) {
    const same = outages.get(cell) === outage;
    const gap = same ? Math.min((probeGaps.get(cell) ?? CELL_PROBE_MS) * 2, PROBE_MAX_MS) : probeGaps.get(cell) ?? CELL_PROBE_MS;
    if (same) probeGaps.set(cell, gap);
    probeLater(cell, Math.max(0, started + gap - Date.now()));
  }
}

export function retryDownCells(): void {
  for (const cell of outages.keys()) void probe(cell);
}

function dispatch(a: Action, source: Source, query?: Query): void {
  if (map && a.scope !== cellToken(map)) return;
  const prev = query ? inboxQueries.get(query) ?? INITIAL_CELLS : sources[source];
  const next = cellsReducer(prev, a);
  if (next === prev) return;
  const reads = inboxReads(prev, a);
  if (reads) reduceHold(reads);
  if (query) inboxQueries.set(query, next);
  else sources[source] = next;
  if (source === "inbox") armFollowUps();
  if (regrey() || query) emit();
}

export function forgetCellInbox(query: Query): void {
  if (!inboxQueries.delete(query)) return;
  armFollowUps();
  regrey();
  emit();
}

type FollowListener = (accounts: ReadonlySet<string>, offset: number, query?: Query) => Promise<void>;
type FollowTimer = { scope: string; timer: ReturnType<typeof setTimeout> };
const followTimers = new Map<Query | undefined, Map<string, FollowTimer>>();
const followListeners = new Set<FollowListener>();

export function onFollowUp(fn: FollowListener): () => void {
  followListeners.add(fn);
  return () => { followListeners.delete(fn); };
}

function armFollowUps(): void {
  if (typeof window === "undefined") return;
  const queries = new Set<Query | undefined>([undefined, ...inboxQueries.keys(), ...followTimers.keys()]);
  for (const query of queries) {
    const state = query ? inboxQueries.get(query) ?? INITIAL_CELLS : sources.inbox;
    const { scope } = state;
    const due = new Map(followUps(state).map((f) => [JSON.stringify([f.cell, f.offset, f.tries, f.accounts]), f]));
    const timers = followTimers.get(query) ?? new Map<string, FollowTimer>();
    for (const [key, entry] of timers) {
      if (entry.scope === scope && due.has(key)) continue;
      clearTimeout(entry.timer);
      timers.delete(key);
    }
    for (const [key, { cell, offset, accounts, delayMs }] of due) {
      if (timers.has(key)) continue;
      const entry = { scope, timer: setTimeout(async () => {
        if (timers.get(key) !== entry) return;
        const ids = new Set(accounts);
        await Promise.allSettled([...followListeners].map(async (fn) => fn(ids, offset, query)));
        if (timers.get(key) === entry) dispatch({ type: "followUpFailed", scope, cell, offset, asked: accounts }, "inbox", query);
      }, delayMs) };
      timers.set(key, entry);
    }
    if (timers.size) followTimers.set(query, timers);
    else followTimers.delete(query);
  }
}

function reduceHold(a: HoldAction): void {
  const next = holdReducer(hold, a);
  if (next === hold) return;
  hold = next;
  armHold();
}

function armHold(): void {
  clearTimeout(holdTimer);
  const at = holdExpiry(hold, Date.now());
  if (at !== null) holdTimer = setTimeout(() => { if (regrey()) emit(); armHold(); }, at - Date.now());
}

export function setStreamGrey(ids: ReadonlySet<string>): void {
  streamGrey = ids;
  reduceHold({ type: "stream", down: ids, now: Date.now() });
  if (regrey()) emit();
}

export function useStreamReconnecting(): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, () => reconnecting, () => reconnecting);
}

export function useGreyAccounts(): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, () => grey, () => grey);
}

export function useLoadingAccounts(): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, () => loading, () => loading);
}

export function useInboxCellStatus(query: Query | undefined): {
  grey: ReadonlySet<string>; loading: ReadonlySet<string>; rereading: ReadonlySet<string>; quiet: ReadonlySet<string>; inbox?: CellsState; causes: ReadonlyMap<string, WaitCause>;
} {
  const snapshot = () => query ? sharedGrey : grey;
  const pendingSnapshot = () => query ? sharedLoading : loading;
  const shared = useSyncExternalStore(subscribe, snapshot, snapshot);
  const pending = useSyncExternalStore(subscribe, pendingSnapshot, pendingSnapshot);
  const inbox = useSyncExternalStore(subscribe, () => query && inboxQueries.get(query), () => undefined);
  const why = useSyncExternalStore(subscribe, () => sharedCauses, () => sharedCauses);
  const sharedReread = useSyncExternalStore(subscribe, () => sharedRereading, () => sharedRereading);
  const hush = useSyncExternalStore(subscribe, () => quiet, () => quiet);
  return useMemo(() => ({
    grey: inbox ? new Set([...shared, ...[...greyAccounts(inbox)].filter((id) => !hush.has(id))]) : shared,
    loading: inbox ? new Set([...pending, ...[...loadingAccounts(inbox)].filter((id) => !hush.has(id))]) : pending,
    rereading: inbox ? new Set([...sharedReread, ...rereadingAccounts(inbox)]) : sharedReread,
    quiet: hush,
    inbox,
    causes: inbox ? queryCauses(why, inboxCauses(inbox)) : why,
  }), [shared, pending, inbox, why, sharedReread, hush]);
}

export function useDownCells(): readonly DownCell[] {
  return useSyncExternalStore(subscribe, () => downCells, () => downCells);
}

const cellsUpdating = () => (cellMode() && map ? bannerOn(shownUpd) : null);

export function useCellsUpdating(): boolean | null {
  return useSyncExternalStore(subscribe, cellsUpdating, () => null);
}

export const downKey = (platform: string | null | undefined, accountId: string) =>
  `${accountPlatform({ platform })}:${accountId}`;

export function useDownAccounts(): ReadonlySet<string> {
  const down = useDownCells();
  return useMemo(() => new Set(down.flatMap((d) => d.accounts.map((a) => downKey(a.platform, a.account_id)))), [down]);
}

export function useAnyDownAccounts(): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, () => anyDownAccounts, () => anyDownAccounts);
}

export function cellIsDown(e: unknown): boolean {
  const name = (e as Error | null)?.name;
  if (name === "TimeoutError") return true;
  if (name === "AbortError") return false;
  if (!(e instanceof RelayError)) {
    return e instanceof TypeError && /^(failed to fetch|fetch failed|load failed|networkerror when attempting to fetch)/i.test(e.message);
  }
  const bareEdgeAnswer = typeof e.body === "string" || e.body == null;
  return e.status >= 502 && e.status <= 504 && e.upstreamStatus === undefined && bareEdgeAnswer;
}

export const cellFault = (e: unknown): boolean => e instanceof RelayError && e.status >= 500;

export const cellPartialError = (e: unknown): boolean => cellIsDown(e) || timedOut(e) || cellFault(e);

const bundleFlights = new Map<string, Promise<unknown>>();
type FirstPage = { token: string; flight: Promise<unknown> };
const firstPages = new Map<string, Set<FirstPage>>();

export interface CellJob {
  cell: string;
  accounts: string[];
  signal: AbortSignal;
}

export type CellResult<T> =
  | { cell: string; accounts: string[]; ok: true; value: T; partial: string[] }
  | { cell: string; accounts: string[]; ok: false };

export async function askCells<T>(
  m: CellMap, accounts: readonly string[], outer: AbortSignal | undefined,
  run: (job: CellJob) => Promise<{ value: T; partial: string[]; refreshing?: string[]; retryable?: string[]; failed?: string[] }>,
  { source = "inbox", greyAfterMs, onLate, offset = 0, followUp = false, retry = false, deferAnswer, query }: {
    source?: Source; greyAfterMs?: number; onLate?: (results: CellResult<T>[]) => void; offset?: number; followUp?: boolean; retry?: boolean; deferAnswer?: (settle: (merged: boolean) => void) => void; query?: Query;
  } = {},
): Promise<CellResult<T>[]> {
  const scope = cellToken(m);
  const groups = groupByCell(accounts, m);
  const settled = new Map<string, CellResult<T>>();
  const all = Promise.all(groups.map(async ([cell, ids]) => {
    if (!followUp) dispatch({ type: "ask", scope, cell, offset, accounts: ids, retry }, source, query);
    const release = () => {
      const state = query ? inboxQueries.get(query) : sources[source];
      if (state?.cells[cell]?.[offset]?.asking === ids) {
        dispatch({ type: "followUpFailed", scope, cell, offset, asked: ids }, source, query);
      }
    };
    const keys = [cellWaitKey(cell), ...ids.map(accountWaitKey)];
    type Failure = { ok: false; error: unknown; late: boolean; controlWait: boolean };
    const attempt = async (retried: boolean): Promise<{ ok: true; got: Awaited<ReturnType<typeof run>> } | Failure> => {
      const pt = paintTimer();
      const timer = pt.signal;
      const watch = controlWatch(keys);
      try {
        return { ok: true, got: await run({ cell, accounts: ids, signal: outer ? AbortSignal.any([outer, timer]) : timer }) };
      } catch (error) {
        if (outer?.aborted) throw error;
        const late = !(error instanceof RelayError) && (timer.aborted || timedOut(error));
        const controlWait = watch.waited();
        if (!late || !controlWait || retried) return { ok: false, error, late, controlWait };
        await abortable(watch.renewed(), outer);
        return attempt(true);
      } finally {
        pt.clear();
        watch.end();
      }
    };
    const fail = ({ error, late = false, controlWait = false }: Partial<Failure>): CellResult<T> => {
      dispatch(followUp ? { type: "followUpFailed", scope, cell, offset, asked: ids } : { type: late ? "timedOut" : "failed", scope, cell, offset }, source, query);
      const down = (!followUp && late) || (!late && cellIsDown(error));
      noteVerdict(cell, cellVerdict({ down, timedOut: late, controlWait }), scope);
      return { cell, accounts: ids, ok: false };
    };
    let result: CellResult<T>;
    try {
      const answer = await attempt(false);
      if (!answer.ok) result = fail(answer);
      else {
        const { value, partial, refreshing, retryable = [], failed = partial.filter((id) => !retryable.includes(id)) } = answer.got;
        outer?.throwIfAborted();
        const commit = () => dispatch(followUp ? { type: "followedUp", scope, cell, offset, asked: ids, failed, refreshing, retryable }
          : { type: "answered", scope, cell, offset, asked: ids, failed, refreshing, retryable }, source, query);
        if (deferAnswer) deferAnswer((merged) => {
          if (merged) commit();
          else if (!followUp) release();
        });
        else commit();
        noteOutcome(cell, false, scope);
        result = { cell, accounts: ids, ok: true, value, partial: [...new Set([...partial, ...(refreshing ?? [])])] };
      }
    } catch (error) {
      if (outer?.aborted) {
        if (!followUp) release();
        throw error;
      }
      result = fail({ error });
    }
    settled.set(cell, result);
    return result;
  }));
  if (greyAfterMs === undefined) return all;
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([all, new Promise<CellResult<T>[]>((resolve) => {
      timer = setTimeout(() => {
        for (const [cell] of groups) {
          if (settled.has(cell)) continue;
          dispatch({ type: "late", scope, cell, offset }, source, query);
        }
        void all.then(onLate, () => {});
        resolve(groups.flatMap(([cell]) => settled.get(cell) ?? []));
      }, greyAfterMs);
    })]);
  } finally {
    clearTimeout(timer);
  }
}

export async function controlCell(): Promise<string | null> {
  return cellMode() ? (await loadCellMap()).control ?? null : null;
}

export interface PerRelayOptions {
  timeoutMs?: number | null;
  signal?: AbortSignal;
}

export async function perRelay<T>(
  read: (cellId: string | null, signal?: AbortSignal) => Promise<T>,
  opts?: PerRelayOptions,
): Promise<RelayPart<T>[]> {
  const m = cellMode() ? await loadCellMap() : null;
  const timeoutMs = opts?.timeoutMs === undefined ? (m ? CELL_FANOUT_TIMEOUT_MS : null) : opts.timeoutMs;
  return settleReads(m ? relaysOf(m) : [null], m?.control ?? null, read, { timeoutMs, signal: opts?.signal });
}

export async function creatorAndControl<T>(
  accountId: string,
  read: (cellId: string | null, signal?: AbortSignal) => Promise<T>,
  opts?: PerRelayOptions,
): Promise<RelayPart<T>[]> {
  let m = await loadCellMap();
  let placed = m.accounts.find((a) => a.account_id === accountId)?.cell ?? null;
  if (!placed) {
    m = await refreshCellMap().catch(() => m);
    placed = m.accounts.find((a) => a.account_id === accountId)?.cell ?? null;
  }
  const control = m.control ?? null;
  const cells = [...new Set([placed, control].filter((c): c is string => !!c))];
  const timeoutMs = opts?.timeoutMs === undefined ? CELL_FANOUT_TIMEOUT_MS : opts.timeoutMs;
  const parts = await settleReads(cells, control, read, { timeoutMs, signal: opts?.signal });
  if (!placed) {
    parts.push({ cell: "unknown", control: false, ok: false, error: new Error(`Creator ${accountId} is not in the Cell map`) });
  }
  return parts;
}

export function perCreatorCell<T>(
  read: (cellId: string | null, signal?: AbortSignal) => Promise<T>,
  opts?: PerRelayOptions,
): Promise<RelayPart<T>[]> {
  const timeoutMs = opts?.timeoutMs === undefined ? CELL_FANOUT_TIMEOUT_MS : opts.timeoutMs;
  return withCellRead((cells) => settleReads(cells, null, read, { timeoutMs, signal: opts?.signal }));
}

async function settleReads<T>(cells: (string | null)[], controlCell: string | null,
  read: (cellId: string | null, signal?: AbortSignal) => Promise<T>, opts?: PerRelayOptions,
): Promise<RelayPart<T>[]> {
  const settled = await Promise.allSettled(cells.map(async (cell) => {
    const t = cellTimeoutSignal(opts?.signal, opts?.timeoutMs);
    try {
      return await abortable(read(cell, t.signal), t.signal);
    } finally {
      t.clear();
    }
  }));
  if (opts?.signal?.aborted) throw opts.signal.reason;
  return settled.map((s, i) => {
    const cell = cells[i];
    const control = cell === controlCell;
    return s.status === "fulfilled" ? { cell, control, ok: true, value: s.value } : { cell, control, ok: false, error: s.reason };
  });
}

export class CellMapChanged extends Error {
  constructor() { super("Cell map changed during read"); }
}

export async function withCellRead<T>(read: (cells: string[], token: string, m: CellMap) => Promise<T>): Promise<T> {
  const m = map && Date.now() < mapFreshUntil ? map : await refreshCellMap().catch((e: unknown) => {
    if (map && cellIsDown(e)) return map;
    throw e;
  });
  const token = cellToken(m);
  const cells = [...new Set(m.accounts.map((a) => a.cell))].sort((a, b) => a.localeCompare(b));
  const result = await read(cells, token, m);
  if (cellScopeToken() !== token) throw new CellMapChanged();
  return result;
}

type CellRead<T> = (cell: string, signal?: AbortSignal) => Promise<T>;

export function eachCellSettled<T>(
  read: CellRead<T>,
  { exclude = false, timeoutMs, signal }: { exclude?: boolean; timeoutMs?: number; signal?: AbortSignal } = {},
) {
  return withCellRead((cells, token) => Promise.all(cells.map(async (cell) => {
    const cap = exclude || timeoutMs != null ? (timeoutMs ?? CELL_PAINT_MS) : null;
    const t = cellTimeoutSignal(signal, cap);
    const watch = controlWatch([cellWaitKey(cell)]);
    try {
      const value = await abortable(read(cell, t.signal), t.signal);
      noteOutcome(cell, false, token);
      return { cell, ok: true as const, value };
    } catch (error) {
      if (signal?.aborted) throw error;
      const late = t.timedOut();
      const down = !late && cellIsDown(error);
      if (!late) noteVerdict(cell, cellVerdict({ down, timedOut: timedOut(error), controlWait: watch.waited() }), token);
      return { cell, ok: false as const, down, late, error };
    } finally {
      t.clear();
      watch.end();
    }
  })));
}

export async function eachCell<T>(read: CellRead<T>, { exclude = false, signal }: { exclude?: boolean; signal?: AbortSignal } = {}): Promise<T[]> {
  const settled = await eachCellSettled(read, { exclude, signal });
  const ok = settled.flatMap((s) => s.ok ? [s.value] : []);
  const failed = settled.filter((s) => !s.ok);
  const hard = failed.find((s) => !exclude || (!s.down && !s.late));
  if (hard || (failed.length && !ok.length)) throw (hard ?? failed[0]).error;
  return ok;
}

export function cellBundle(m: CellMap, cell: string, accounts: readonly string[], cursor: number, signal: AbortSignal,
  caller?: ListCaller, up?: readonly string[]): Promise<unknown> {
  const key = `${cellToken(m)}|${cell}|${cursor}|${accounts.join(",")}`;
  let f = bundleFlights.get(key);
  if (!f) {
    const qs = new URLSearchParams({ cursor: String(cursor), accounts: accounts.join(","), deadline_ms: String(CELL_DEADLINE_MS) });
    let page: FirstPage | undefined;
    const pt = paintTimer();
    const flight = relay.get(`/admin/screens/inbox?${qs}`, { cellId: cell, ...(caller ? { caller } : {}), up }, pt.signal)
      .finally(() => {
        pt.clear();
        bundleFlights.delete(key);
        if (page) for (const id of accounts) firstPages.get(id)?.delete(page);
      });
    f = flight;
    bundleFlights.set(key, flight);
    if (cursor === 0) {
      page = { token: cellToken(m), flight };
      for (const id of accounts) firstPages.set(id, (firstPages.get(id) ?? new Set()).add(page));
    }
  }
  return abortable(f, signal);
}

export async function firstPageFlight(accountId: string, waitMs: number, signal?: AbortSignal): Promise<unknown> {
  const m = await abortable(loadCellMap().catch(() => null), signal);
  if (!m) return undefined;
  const find = () => {
    const token = cellScopeToken();
    return [...(firstPages.get(accountId) ?? [])].reverse().find((p) => p.token === token);
  };
  const page = find() ?? await abortable(new Promise((r) => setTimeout(r, waitMs)), signal).then(find);
  if (!page) return undefined;
  const answer = await abortable(page.flight.catch(() => undefined), signal);
  return cellScopeToken() === page.token ? answer : undefined;
}
