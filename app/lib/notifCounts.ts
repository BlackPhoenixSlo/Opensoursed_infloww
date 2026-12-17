import type { QueryClient } from "@tanstack/react-query";

import { eventBus } from "@/lib/events";
import { ALL_FILTER, mapOfTypeToKey, type FilterId, type NotifTypeKey } from "@/lib/notifSettings";

export type NotifCounts = Readonly<Record<string, number>>;

export type CountEvent =
  | { kind: "tabRead"; id: FilterId }
  | { kind: "rowRead"; key: NotifTypeKey | null }
  | { kind: "arrived"; key: NotifTypeKey | null };

export const countKey = (accountId: string) => ["of-notif-count", accountId] as const;

const NONE: NotifCounts = {};

export function parseNotifCounts(raw: unknown): NotifCounts {
  if (typeof raw === "number") return Number.isFinite(raw) && raw > 0 ? { [ALL_FILTER]: raw } : NONE;
  if (!raw || typeof raw !== "object") return NONE;
  const out: Record<string, number> = {};
  for (const [k, v] of Object.entries(raw)) {
    const n = Number(v);
    if ((typeof v === "number" || typeof v === "string") && v !== "" && Number.isFinite(n) && n >= 0) out[k] = n;
  }
  return out;
}

export function tabCount(counts: NotifCounts, id: FilterId): number {
  return counts[id] ?? 0;
}

const less = (n: number | undefined, by: number) => Math.max(0, (n ?? 0) - by);

export function countsAfter(counts: NotifCounts, ev: CountEvent): NotifCounts {
  switch (ev.kind) {
    case "tabRead": {
      if (ev.id === ALL_FILTER) return Object.fromEntries(Object.keys(counts).map((k) => [k, 0]));
      const had = counts[ev.id] ?? 0;
      return had ? { ...counts, [ev.id]: 0, [ALL_FILTER]: less(counts[ALL_FILTER], had) } : counts;
    }
    case "rowRead": {
      const next: Record<string, number> = { ...counts, [ALL_FILTER]: less(counts[ALL_FILTER], 1) };
      if (ev.key && counts[ev.key]) next[ev.key] = less(counts[ev.key], 1);
      return next;
    }
    case "arrived": {
      const next: Record<string, number> = { ...counts, [ALL_FILTER]: (counts[ALL_FILTER] ?? 0) + 1 };
      if (ev.key) next[ev.key] = (counts[ev.key] ?? 0) + 1;
      return next;
    }
  }
}

interface ReadableRow { id?: unknown; type?: string; isRead?: unknown }

export type RowMatch = { id: string | number } | { tab: FilterId };

export function readRows<T extends ReadableRow>(rows: readonly T[], match: RowMatch): readonly T[] {
  const hit = (n: T) => "id" in match
    ? n.id != null && String(n.id) === String(match.id)
    : match.tab === ALL_FILTER || mapOfTypeToKey(n.type) === match.tab;
  return rows.some((n) => n.isRead === false && hit(n))
    ? rows.map((n) => (n.isRead === false && hit(n) ? { ...n, isRead: true } : n))
    : rows;
}

export function sameNotifCounts(a: NotifCounts | undefined, b: NotifCounts): boolean {
  if (a === b) return true;
  if (!a) return false;
  const aKeys = Object.keys(a);
  const bKeys = Object.keys(b);
  if (aKeys.length !== bKeys.length) return false;
  for (const k of aKeys) if (a[k] !== b[k]) return false;
  return true;
}

const pendingCounts = new WeakMap<QueryClient, Map<string, NotifCounts>>();
const pendingReads = new WeakMap<QueryClient, Map<string, RowMatch[]>>();
const activeNotifClients = new Set<QueryClient>();
let notifFlusherBound = false;

function bindNotifFlusher(): boolean {
  if (!eventBus?.inBatch?.() || !eventBus?.onBatchEnd) return false;
  if (!notifFlusherBound) {
    notifFlusherBound = true;
    eventBus.onBatchEnd(flushPendingNotifCounts);
  }
  return true;
}

function applyReadMatches(qc: QueryClient, accountId: string, matches: readonly RowMatch[]): void {
  for (const q of qc.getQueryCache().findAll({ queryKey: ["notif-list", accountId] })) {
    const old = q.state.data;
    if (!Array.isArray(old)) continue;
    let next: readonly ReadableRow[] = old;
    for (const m of matches) next = readRows(next, m);
    if (next !== old) qc.setQueryData<readonly ReadableRow[]>(q.queryKey, next);
  }
}

function flushPendingNotifCounts(): void {
  if (!activeNotifClients.size) return;
  const clients = [...activeNotifClients];
  activeNotifClients.clear();
  for (const qc of clients) {
    const countsByAcct = pendingCounts.get(qc);
    pendingCounts.delete(qc);
    if (countsByAcct) {
      for (const [accountId, next] of countsByAcct) {
        const cur = qc.getQueryData<NotifCounts>(countKey(accountId));
        if (!sameNotifCounts(cur, next)) qc.setQueryData<NotifCounts>(countKey(accountId), next);
      }
    }
    const readsByAcct = pendingReads.get(qc);
    pendingReads.delete(qc);
    if (readsByAcct) {
      for (const [accountId, matches] of readsByAcct) applyReadMatches(qc, accountId, matches);
    }
  }
}

export function applyCountEvent(qc: QueryClient, accountId: string, ev: CountEvent): void {
  const staged = pendingCounts.get(qc);
  const hasStaged = staged?.has(accountId) ?? false;
  const cur = hasStaged ? staged!.get(accountId) : qc.getQueryData<NotifCounts>(countKey(accountId));
  if (cur === undefined) return;
  const parsed = parseNotifCounts(cur);
  const next = countsAfter(parsed, ev);
  if (sameNotifCounts(parsed, next)) return;
  if (bindNotifFlusher()) {
    let byAcct = pendingCounts.get(qc);
    if (!byAcct) pendingCounts.set(qc, (byAcct = new Map()));
    byAcct.set(accountId, next);
    activeNotifClients.add(qc);
    return;
  }
  qc.setQueryData<NotifCounts>(countKey(accountId), next);
}

export function writeCounts(qc: QueryClient, accountId: string, raw: unknown): void {
  const next = parseNotifCounts(raw);
  const staged = pendingCounts.get(qc);
  const cur = staged?.has(accountId) ? staged.get(accountId) : qc.getQueryData<NotifCounts>(countKey(accountId));
  if (sameNotifCounts(cur, next)) return;
  if (bindNotifFlusher()) {
    let byAcct = pendingCounts.get(qc);
    if (!byAcct) pendingCounts.set(qc, (byAcct = new Map()));
    byAcct.set(accountId, next);
    activeNotifClients.add(qc);
    return;
  }
  qc.setQueryData<NotifCounts>(countKey(accountId), next);
}

export function markListRowsRead(qc: QueryClient, accountId: string, match: RowMatch): void {
  if (bindNotifFlusher()) {
    let byAcct = pendingReads.get(qc);
    if (!byAcct) pendingReads.set(qc, (byAcct = new Map()));
    const list = byAcct.get(accountId);
    if ("tab" in match && match.tab === ALL_FILTER) {
      byAcct.set(accountId, [match]);
    } else if (!list) {
      byAcct.set(accountId, [match]);
    } else if (!(list.length === 1 && "tab" in list[0] && list[0].tab === ALL_FILTER)) {
      list.push(match);
    }
    activeNotifClients.add(qc);
    return;
  }
  applyReadMatches(qc, accountId, [match]);
}
