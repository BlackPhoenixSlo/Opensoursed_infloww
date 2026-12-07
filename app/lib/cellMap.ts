"use client";

import { useEffect, useMemo, useSyncExternalStore } from "react";

import { cellMode } from "@/lib/cellFlag";
import { accountPlatform } from "@/lib/platform";
import type { ListCaller } from "@/hooks/chatListLoadMore";
import { relay, RelayError, STALE_CELL_GEN_EVENT } from "@/lib/relay";
import { relaysOf, type RelayPart } from "@/lib/relayParts";
import {
  CELL_DEADLINE_MS, CELL_PAINT_MS, cellsReducer, cellToken, followUps, greyAccounts, groupByCell, INITIAL_CELLS,
  loadingAccounts,
  type Action, type CellMap, type CellsState, type PlacedAccount,
} from "@/lib/cellInbox";

// Never persisted: a revoke bumps grant_gen, and a stale copy would key the inbox to the pre-revoke cache.
let map: CellMap | null = null;
let flight: Promise<CellMap> | null = null;
const REFRESH_INTERVAL_MS = 1_000;
let refreshAfter = -Infinity;
let mapFreshUntil = -Infinity;
let staleBypassUsed = false;
type Source = "inbox" | "roster" | "seed";
const initialSources: Record<Source, CellsState> = { inbox: INITIAL_CELLS, roster: INITIAL_CELLS, seed: INITIAL_CELLS };
let sources = { ...initialSources };

function refreshOnStale(event: Event) {
  const reason = (event as CustomEvent).detail?.reason;
  if (reason) void refreshCellMap(reason === "stale").catch(() => {});
}
let grey: ReadonlySet<string> = new Set();
let loading: ReadonlySet<string> = new Set();
let lastDown = new Map<string, boolean>();
let downCells: readonly DownCell[] = [];
let mapGrey: readonly string[] = [];
let streamGrey: ReadonlySet<string> = new Set();
const listeners = new Set<() => void>();
const emit = () => { for (const l of listeners) l(); };
const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };
export const onCellMap = subscribe;

export function loadCellMap(): Promise<CellMap> {
  if (map) return Promise.resolve(map);
  return refreshCellMap();
}

export function refreshCellMap(stale = false): Promise<CellMap> {
  if (typeof window !== "undefined") window.addEventListener(STALE_CELL_GEN_EVENT, refreshOnStale);
  if (flight) return flight;
  const delay = refreshAfter - Date.now();
  const bypass = delay > 0 && stale && !staleBypassUsed;
  const read = () => relay.get<CellMap>("/auth/cells", undefined, AbortSignal.timeout(CELL_PAINT_MS));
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
      sources = { ...initialSources };
      lastDown = new Map();
      map = m;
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
  refreshAfter = -Infinity;
  mapFreshUntil = -Infinity;
  staleBypassUsed = false;
  if (typeof window !== "undefined") window.removeEventListener(STALE_CELL_GEN_EVENT, refreshOnStale);
  sources = { ...initialSources };
  lastDown = new Map();
  for (const t of probes.values()) clearTimeout(t);
  probes.clear();
  downCells = [];
  grey = new Set();
  loading = new Set();
  streamGrey = new Set();
  mapGrey = [];
  bundleFlights.clear();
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

const sameSet = (a: ReadonlySet<string>, b: ReadonlySet<string>) => a.size === b.size && [...a].every((id) => b.has(id));

function regrey(): boolean {
  const answered = new Set(Object.values(sources.inbox.cells).flatMap((cell) => cell.outcome === "ok" ? cell.accounts : []));
  const fallback = (of: (s: CellsState) => ReadonlySet<string>) =>
    [...of(sources.roster), ...of(sources.seed)].filter((id) => !answered.has(id));
  const down = [...lastDown].filter(([, d]) => d).map(([cell]) => cell).sort((a, b) => a.localeCompare(b))
    .map((cell) => ({ cell, accounts: (map?.accounts ?? []).filter((a) => a.cell === cell) }));
  const g = new Set([...greyAccounts(sources.inbox), ...fallback(greyAccounts), ...streamGrey, ...mapGrey]);
  const l = new Set([...loadingAccounts(sources.inbox), ...fallback(loadingAccounts)].filter((id) => !g.has(id)));
  const downSame = down.length === downCells.length && down.every((d, i) => d.cell === downCells[i].cell);
  if (!downSame) downCells = down;
  const greySame = sameSet(g, grey);
  const loadingSame = sameSet(l, loading);
  if (!greySame) grey = g;
  if (!loadingSame) loading = l;
  return !(downSame && greySame && loadingSame);
}

const upListeners = new Set<() => void>();
const probes = new Map<string, ReturnType<typeof setTimeout>>();
const PROBE_FIRST_MS = 10_000;
const PROBE_MAX_MS = 60_000;

export function onCellsUp(fn: () => void): () => void {
  upListeners.add(fn);
  return () => { upListeners.delete(fn); };
}

function noteOutcome(cell: string, down: boolean, scope = cellScopeToken()): void {
  if (!map || scope !== cellToken(map)) return;
  const was = lastDown.get(cell);
  if (was === down) return;
  lastDown.set(cell, down);
  if (down) probeLater(cell, PROBE_FIRST_MS);
  else {
    clearTimeout(probes.get(cell));
    probes.delete(cell);
  }
  if (regrey()) emit();
  if (was && !down) for (const fn of upListeners) fn();
}

function probeLater(cell: string, ms: number): void {
  if (typeof window === "undefined") return;
  clearTimeout(probes.get(cell));
  probes.set(cell, setTimeout(() => void probe(cell, ms), ms));
}

async function probe(cell: string, ms: number): Promise<void> {
  const scope = cellScopeToken();
  if (!lastDown.get(cell) || !scope) return;
  if (typeof document !== "undefined" && document.hidden) return probeLater(cell, ms);
  let up = true;
  try {
    await relay.get("/admin/automation-kinds", { cellId: cell, priority: "background" }, AbortSignal.timeout(CELL_PAINT_MS));
  } catch (e) {
    up = !cellIsDown(e);
  }
  if (up) noteOutcome(cell, false, scope);
  else probeLater(cell, Math.min(ms * 2, PROBE_MAX_MS));
}

export function retryDownCells(): void {
  for (const [cell, down] of lastDown) if (down) void probe(cell, PROBE_FIRST_MS);
}

function dispatch(a: Action, source: Source): void {
  if (map && a.scope !== cellToken(map)) return;
  const prev = sources[source];
  const next = cellsReducer(prev, a);
  if (next === prev) return;
  sources[source] = next;
  if (source === "inbox") armFollowUps();
  if (regrey()) emit();
}

const followTimers = new Map<string, { at: string; timer: ReturnType<typeof setTimeout> }>();
const followListeners = new Set<(accounts: ReadonlySet<string>) => void>();

export function onFollowUp(fn: (accounts: ReadonlySet<string>) => void): () => void {
  followListeners.add(fn);
  return () => { followListeners.delete(fn); };
}

function armFollowUps(): void {
  if (typeof window === "undefined") return;
  const scope = sources.inbox.scope;
  const due = new Map(followUps(sources.inbox).map((f) => [f.cell, f]));
  for (const [cell, t] of followTimers) {
    const f = due.get(cell);
    if (f && t.at === `${scope}|${f.tries}`) continue;
    clearTimeout(t.timer);
    followTimers.delete(cell);
  }
  for (const [cell, f] of due) {
    if (followTimers.has(cell)) continue;
    const at = `${scope}|${f.tries}`;
    followTimers.set(cell, { at, timer: setTimeout(() => {
      if (followTimers.get(cell)?.at !== at) return;
      const accounts = new Set(f.accounts);
      if (!followListeners.size) dispatch({ type: "followUpFailed", scope, cell }, "inbox");
      for (const fn of followListeners) fn(accounts);
    }, f.delayMs) });
  }
}

export function setStreamGrey(ids: ReadonlySet<string>): void {
  streamGrey = ids;
  if (regrey()) emit();
}

export function useGreyAccounts(): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, () => grey, () => grey);
}

export function useLoadingAccounts(): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, () => loading, () => loading);
}

export function useDownCells(): readonly DownCell[] {
  return useSyncExternalStore(subscribe, () => downCells, () => downCells);
}

export const downKey = (platform: string | null | undefined, accountId: string) =>
  `${accountPlatform({ platform })}:${accountId}`;

export function useDownAccounts(): ReadonlySet<string> {
  const down = useDownCells();
  return useMemo(() => new Set(down.flatMap((d) => d.accounts.map((a) => downKey(a.platform, a.account_id)))), [down]);
}

export function cellIsDown(e: unknown): boolean {
  const name = (e as Error | null)?.name;
  if (name === "TimeoutError") return true;
  if (name === "AbortError") return false;
  if (!(e instanceof RelayError)) {
    return e instanceof TypeError && /^(failed to fetch|fetch failed|load failed|networkerror when attempting to fetch)/i.test(e.message);
  }
  return e.status >= 502 && e.status <= 504 && e.upstreamStatus === undefined;
}

const bundleFlights = new Map<string, Promise<unknown>>();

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
  run: (job: CellJob) => Promise<{ value: T; partial: string[]; refreshing?: string[]; failed?: string[] }>,
  { source = "inbox", greyAfterMs, onLate, followUp = false, retry = false }: {
    source?: Source; greyAfterMs?: number; onLate?: (results: CellResult<T>[]) => void; followUp?: boolean; retry?: boolean;
  } = {},
): Promise<CellResult<T>[]> {
  const scope = cellToken(m);
  const groups = groupByCell(accounts, m);
  const settled = new Map<string, CellResult<T>>();
  const all = Promise.all(groups.map(async ([cell, ids]) => {
    if (!followUp) dispatch({ type: "ask", scope, cell, accounts: ids, retry }, source);
    const timer = AbortSignal.timeout(CELL_PAINT_MS);
    const signal = outer ? AbortSignal.any([outer, timer]) : timer;
    let result: CellResult<T>;
    try {
      const { value, partial, refreshing, failed } = await run({ cell, accounts: ids, signal });
      dispatch(followUp ? { type: "followedUp", scope, cell, asked: ids, partial, refreshing, failed }
        : { type: "answered", scope, cell, partial, refreshing, failed }, source);
      noteOutcome(cell, false, scope);
      result = { cell, accounts: ids, ok: true, value, partial };
    } catch (e) {
      if (outer?.aborted) throw e;
      const late = timer.aborted || (e as Error)?.name === "TimeoutError";
      dispatch(followUp ? { type: "followUpFailed", scope, cell } : { type: late ? "timedOut" : "failed", scope, cell }, source);
      if (followUp ? !late && cellIsDown(e) : late || cellIsDown(e)) noteOutcome(cell, true, scope);
      result = { cell, accounts: ids, ok: false };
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
          dispatch({ type: "late", scope, cell }, source);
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

export async function perRelay<T>(read: (cellId: string | null) => Promise<T>): Promise<RelayPart<T>[]> {
  const m = cellMode() ? await loadCellMap() : null;
  return settleReads(m ? relaysOf(m) : [null], m?.control ?? null, read);
}

export function perCreatorCell<T>(read: (cellId: string | null) => Promise<T>): Promise<RelayPart<T>[]> {
  return withCellRead((cells) => settleReads(cells, null, read));
}

async function settleReads<T>(cells: (string | null)[], controlCell: string | null,
  read: (cellId: string | null) => Promise<T>,
): Promise<RelayPart<T>[]> {
  const settled = await Promise.allSettled(cells.map((cell) => read(cell)));
  return settled.map((s, i) => {
    const cell = cells[i];
    const control = cell === controlCell;
    return s.status === "fulfilled" ? { cell, control, ok: true, value: s.value } : { cell, control, ok: false, error: s.reason };
  });
}

export async function withCellRead<T>(read: (cells: string[], token: string) => Promise<T>): Promise<T> {
  const m = map && Date.now() < mapFreshUntil ? map : await refreshCellMap();
  const token = cellToken(m);
  const cells = [...new Set(m.accounts.map((a) => a.cell))].sort((a, b) => a.localeCompare(b));
  const result = await read(cells, token);
  if (cellScopeToken() !== token) throw new Error("Cell map changed during read");
  return result;
}

type CellRead<T> = (cell: string, signal?: AbortSignal) => Promise<T>;

export function eachCellSettled<T>(read: CellRead<T>, { exclude = false }: { exclude?: boolean } = {}) {
  return withCellRead((cells, token) => Promise.all(cells.map(async (cell) => {
    const paint = exclude ? AbortSignal.timeout(CELL_PAINT_MS) : undefined;
    try {
      const value = await read(cell, paint);
      noteOutcome(cell, false, token);
      return { cell, ok: true as const, value };
    } catch (error) {
      const late = paint?.aborted === true;
      const down = !late && cellIsDown(error);
      if (down) noteOutcome(cell, true, token);
      return { cell, ok: false as const, down, late, error };
    }
  })));
}

export async function eachCell<T>(read: CellRead<T>, { exclude = false }: { exclude?: boolean } = {}): Promise<T[]> {
  const settled = await eachCellSettled(read, { exclude });
  const ok = settled.flatMap((s) => s.ok ? [s.value] : []);
  const failed = settled.filter((s) => !s.ok);
  const hard = failed.find((s) => !exclude || (!s.down && !s.late));
  if (hard || (failed.length && !ok.length)) throw (hard ?? failed[0]).error;
  return ok;
}

export function cellBundle(m: CellMap, cell: string, accounts: readonly string[], cursor: number, signal: AbortSignal,
  caller?: ListCaller): Promise<unknown> {
  const key = `${cellToken(m)}|${cell}|${cursor}|${accounts.join(",")}`;
  let f = bundleFlights.get(key);
  if (!f) {
    const qs = new URLSearchParams({ cursor: String(cursor), accounts: accounts.join(","), deadline_ms: String(CELL_DEADLINE_MS) });
    f = relay.get(`/admin/screens/inbox?${qs}`, { cellId: cell, ...(caller ? { caller } : {}) }, AbortSignal.timeout(CELL_PAINT_MS))
      .finally(() => bundleFlights.delete(key));
    bundleFlights.set(key, f);
  }
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(signal.reason);
    signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    f.then(resolve, reject);
  });
}
