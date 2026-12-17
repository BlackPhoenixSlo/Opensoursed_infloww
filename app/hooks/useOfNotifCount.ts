"use client";


import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";
import { skipToken, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";

import { initialMarkAll, markAllReducer } from "@/components/notificationBellReducer";
import { rowCan, useAccountCan, useAccountRows } from "@/hooks/useAccountRow";
import { useOfReadGate } from "@/hooks/useOfReadGate";
import { relay } from "@/lib/relay";
import { gateOptions } from "@/lib/ofReadGate";
import {
  applyCountEvent, countKey, markListRowsRead, parseNotifCounts, tabCount, writeCounts, type NotifCounts,
} from "@/lib/notifCounts";
import { ALL_FILTER, type FilterId, type NotifTypeKey } from "@/lib/notifSettings";

const NO_COUNTS: NotifCounts = {};

const NO_IDS: readonly string[] = [];
export const COUNT_ROOTS = ["of-notif-count"] as const;

export function useOfNotifCount(accountId: string | null, staleMs = 30_000) {
  const gate = useOfReadGate(accountId ? [accountId] : NO_IDS, COUNT_ROOTS)(accountId ?? "");
  const { enabled, ...gated } = gateOptions(gate);
  const can = useAccountCan(accountId, "notifications") === true;
  const q = useQuery<NotifCounts>({
    queryKey: ["of-notif-count", accountId],
    queryFn: accountId && can && enabled !== false
      ? async ({ signal }) => parseNotifCounts(await relay.get<unknown>(
        "/api/of/v2/users/notifications/count", { accountId, priority: "background" }, signal))
      : skipToken,
    staleTime: staleMs,
    retry: false,
    ...gated,
  });
  const counts = useMemo(() => (q.isError ? NO_COUNTS : parseNotifCounts(q.data)), [q.isError, q.data]);
  return { count: tabCount(counts, ALL_FILTER), counts, refetch: q.refetch };
}

export const NOTIF_READ_PATH = "/api/of/v2/users/notifications/read";

type ReadTarget = { tab: FilterId } | { id: string | number; key: NotifTypeKey | null };

const readPath = (t?: ReadTarget) => !t ? NOTIF_READ_PATH
  : "id" in t ? `${NOTIF_READ_PATH}?id=${encodeURIComponent(String(t.id))}`
    : t.tab === ALL_FILTER ? NOTIF_READ_PATH : `${NOTIF_READ_PATH}?type=${encodeURIComponent(t.tab)}`;

function useWriteNotifRead() {
  const qc = useQueryClient();
  return useCallback(async (accountId: string, target?: ReadTarget): Promise<boolean> => {
    if (target) {
      applyCountEvent(qc, accountId, "id" in target
        ? { kind: "rowRead", key: target.key } : { kind: "tabRead", id: target.tab });
      markListRowsRead(qc, accountId, "id" in target ? { id: target.id } : { tab: target.tab });
    }
    let resp: { counters?: unknown } | undefined;
    try {
      resp = await relay.post<{ counters?: unknown }>(readPath(target), undefined, { accountId });
    } catch {
      if (target) void qc.invalidateQueries({ queryKey: countKey(accountId) });
      return false;
    }
    // A count read in flight (panel-close re-read) may predate the write: drop it.
    await qc.cancelQueries({ queryKey: countKey(accountId) });
    if (resp?.counters && typeof resp.counters === "object") writeCounts(qc, accountId, resp.counters);
    else void qc.invalidateQueries({ queryKey: countKey(accountId) });
    return true;
  }, [qc]);
}

function useCanMarkNotifRead() {
  const row = useAccountRows();
  return useCallback((accountId: string) => rowCan(row(accountId), "notifications_read") === true, [row]);
}

export function useMarkOfNotifsRead() {
  const canMark = useCanMarkNotifRead();
  const write = useWriteNotifRead();
  return useCallback(async (accountId: string) => canMark(accountId) && write(accountId), [canMark, write]);
}

export function useMarkNotifRead() {
  const canMark = useCanMarkNotifRead();
  const write = useWriteNotifRead();
  return useCallback(async (accountId: string, target: ReadTarget) => canMark(accountId) && write(accountId, target),
    [canMark, write]);
}

export function useMarkAllOfNotifsRead() {
  const canMark = useCanMarkNotifRead();
  const write = useWriteNotifRead();
  const [{ marking, status }, dispatch] = useReducer(markAllReducer, initialMarkAll);
  const running = useRef(false);
  const markAll = useCallback(async (liveIds: readonly string[]): Promise<boolean> => {
    if (running.current) return false;
    const eligible = liveIds.filter(canMark);
    if (!eligible.length) return false;
    running.current = true;
    dispatch({ type: "start" });
    let failed = 0;
    try {
      for (const id of eligible) {
        if (!(await write(id))) failed++;
      }
    } finally {
      running.current = false;
      dispatch({ type: "done", failed, of: eligible.length });
    }
    return failed === 0;
  }, [canMark, write]);
  return { marking, markAll, status };
}

export function useMarkNotifsReadOnce(accountId: string | null, ready: boolean, reread: QueryKey) {
  const qc = useQueryClient();
  const canMark = useCanMarkNotifRead();
  const write = useWriteNotifRead();
  const done = useRef(new Set<string>());
  useEffect(() => {
    if (!ready || !accountId || !canMark(accountId) || done.current.has(accountId)) return;
    done.current.add(accountId);
    void write(accountId).then((ok) => {
      if (ok) void qc.invalidateQueries({ queryKey: reread, exact: true });
    });
  }, [ready, canMark, accountId, write, qc, reread]);
}
