"use client";


import { useCallback, useEffect, useReducer, useRef } from "react";
import { skipToken, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";

import { initialMarkAll, markAllReducer } from "@/components/notificationBellReducer";
import { useAccountCan } from "@/hooks/useAccountRow";
import { useOfReadGate } from "@/hooks/useOfReadGate";
import { relay } from "@/lib/relay";
import { gateOptions } from "@/lib/ofReadGate";

interface NotifCountResp { all?: number }

const NO_IDS: readonly string[] = [];
export const COUNT_ROOTS = ["of-notif-count"] as const;

export function useOfNotifCount(accountId: string | null, staleMs = 30_000) {
  const gate = useOfReadGate(accountId ? [accountId] : NO_IDS, COUNT_ROOTS)(accountId ?? "");
  const { enabled, ...gated } = gateOptions(gate);
  const counts = useAccountCan(accountId, "notifications") === true;
  const q = useQuery<number>({
    queryKey: ["of-notif-count", accountId],
    queryFn: accountId && counts && enabled !== false
      ? async ({ signal }) => {
        const n = Number((await relay.get<NotifCountResp>(
          "/api/of/v2/users/notifications/count", { accountId, priority: "background" }, signal))?.all) || 0;
        return n;
      }
      : skipToken,
    staleTime: staleMs,
    retry: false,
    ...gated,
  });
  return { count: q.isError ? 0 : q.data ?? 0, refetch: q.refetch };
}

export const NOTIF_READ_PATH = "/api/of/v2/users/notifications/read";

export function useMarkOfNotifsRead() {
  const qc = useQueryClient();
  return useCallback(async (accountId: string): Promise<boolean> => {
    let resp: { counters?: NotifCountResp } | undefined;
    try {
      resp = await relay.post<{ counters?: NotifCountResp }>(NOTIF_READ_PATH, undefined, { accountId });
    } catch {
      return false;
    }
    const all = resp?.counters?.all;
    // A count read in flight (panel-close re-read) may predate the write: drop it.
    await qc.cancelQueries({ queryKey: ["of-notif-count", accountId] });
    if (typeof all === "number") {
      qc.setQueryData<number>(["of-notif-count", accountId], all);
    } else void qc.invalidateQueries({ queryKey: ["of-notif-count", accountId] });
    return true;
  }, [qc]);
}

export function useMarkAllOfNotifsRead() {
  const markOfNotifsRead = useMarkOfNotifsRead();
  const [{ marking, status }, dispatch] = useReducer(markAllReducer, initialMarkAll);
  const running = useRef(false);
  const markAll = useCallback(async (liveIds: readonly string[]): Promise<boolean> => {
    if (running.current) return false;
    running.current = true;
    dispatch({ type: "start" });
    let failed = 0;
    try {
      for (const id of liveIds) {
        if (!(await markOfNotifsRead(id))) failed++;
      }
    } finally {
      running.current = false;
      dispatch({ type: "done", failed, of: liveIds.length });
    }
    return failed === 0;
  }, [markOfNotifsRead]);
  return { marking, markAll, status };
}

export function useMarkNotifsReadOnce(accountId: string | null, ready: boolean, reread: QueryKey) {
  const qc = useQueryClient();
  const mark = useMarkOfNotifsRead();
  const done = useRef(new Set<string>());
  useEffect(() => {
    if (!ready || !accountId || done.current.has(accountId)) return;
    done.current.add(accountId);
    void mark(accountId).then((ok) => {
      if (ok) void qc.invalidateQueries({ queryKey: reread, exact: true });
    });
  }, [ready, accountId, mark, qc, reread]);
}
