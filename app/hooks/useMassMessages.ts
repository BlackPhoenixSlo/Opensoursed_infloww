"use client";


import {
  useMutation,
  useQueries,
  useQueryClient,
  type QueryClient,
  type UseQueryResult,
} from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useSyncExternalStore, type Dispatch } from "react";

import { eventBus } from "@/lib/events";
import { relay, type VaultFiles } from "@/lib/relay";
import { CREATOR_POOL, settlePool } from "@/lib/settlePool";

import {
  INITIAL_PROGRESS, queueFrameAction, sendingList,
  type Action, type MassQueueSending,
} from "./massQueueProgress";
import { dispatchMassQueue, getMassQueueSnapshot, subscribeMassQueue } from "./massQueueStore";

const KEY_PREFIX = "mass-messages";

export interface MassMessageRow {
  id: number | string;
  date?: string | null;
  text?: string | null;
  rawText?: string | null;
  giphyId?: string | null;
  isFree?: boolean;
  isTip?: boolean;
  mediaCount?: number;
  media?: Array<{
    id: number;
    type?: string;
    files?: VaultFiles | null;
  }>;
  previews?: number[];
  sentCount?: number;
  viewedCount?: number;
  isCanceled?: boolean;
  canUnsend?: boolean;
  unsendSeconds?: number | null;
  template?: string | null;
  fetched_at?: string | null;
  automationKind?: string | null;
  funnelName?: string | null;
  purchasedCount?: number;
  earningsCents?: number;
  __accountId?: string;
}

interface AdminListResp {
  account_id: string;
  days_back: number;
  items: MassMessageRow[];
  hasMore?: boolean;
  incomplete?: boolean;
}

export type CreatorMassPage = Pick<AdminListResp, "hasMore" | "incomplete"> & {
  accountId: string;
  rows: MassMessageRow[];
};

interface AdminRefreshResp extends AdminListResp {
  written: number;
}

export interface MassMessagesOptions {
  daysBack?: number;
  limit?: number;
}

async function fetchCached(accountId: string, daysBack: number, limit: number): Promise<CreatorMassPage> {
  const qs = new URLSearchParams({
    account_id: accountId,
    days_back: String(daysBack),
    limit: String(limit),
  });
  const resp = await relay.get<AdminListResp>(`/admin/mass-messages?${qs.toString()}`);
  return {
    accountId,
    rows: (resp.items ?? []).map((it) => ({ ...it, __accountId: accountId })),
    hasMore: resp.hasMore,
    incomplete: resp.incomplete,
  };
}

// Not a useMemo on queries.map(q => q.data): on a cold load that list is empty and React compares only the old length, so it never recomputed.
function combineQueries(queries: UseQueryResult<CreatorMassPage>[]) {
  const perCreator = queries.flatMap((q) => (q.data ? [q.data] : []));
  const rows = perCreator
    .flatMap((p) => p.rows)
    .sort((a, b) => {
      const ta = a.date ? new Date(a.date).getTime() : 0;
      const tb = b.date ? new Date(b.date).getTime() : 0;
      return tb - ta;
    });
  return { queries, rows, perCreator };
}

export function useMassMessages(accountIds: string[], opts: MassMessagesOptions = {}) {
  const daysBack = opts.daysBack ?? 30;
  const limit = opts.limit ?? 100;

  const { queries, rows, perCreator } = useQueries({
    queries: accountIds.map((accountId) => ({
      queryKey: [KEY_PREFIX, accountId, daysBack, limit] as const,
      queryFn: () => fetchCached(accountId, daysBack, limit),
      staleTime: 5 * 60 * 1000,
      gcTime: 30 * 60 * 1000,
      refetchOnWindowFocus: false,
      placeholderData: (prev: CreatorMassPage | undefined) => prev,
    })),
    combine: combineQueries,
  });

  const isLoading = queries.some((q) => q.isLoading);
  const isFetching = queries.some((q) => q.isFetching);
  const error = queries.find((q) => q.error)?.error as Error | undefined;

  return { rows, perCreator, isLoading, isFetching, error, queries, daysBack, limit };
}

async function refreshAccount(accountId: string, daysBack: number, limit: number): Promise<number> {
  const qs = new URLSearchParams({
    account_id: accountId,
    days_back: String(daysBack),
    limit: String(limit),
  });
  const resp = await relay.post<AdminRefreshResp>(`/admin/mass-messages/refresh?${qs.toString()}`, undefined);
  return resp.written;
}

export function useRefreshMassMessages() {
  const qc = useQueryClient();
  return useMutation<
    { accountId: string; written: number }[],
    Error,
    { accountIds: string[]; daysBack: number; limit?: number }
  >({
    mutationFn: async ({ accountIds, daysBack, limit = 100 }) => {
      const res = await settlePool(accountIds, CREATOR_POOL, async (accountId) => ({
        accountId,
        written: await refreshAccount(accountId, daysBack, limit),
      }));
      const failed = res.find((r) => r.status === "rejected");
      if (failed) throw failed.reason;
      return res.flatMap((r) => (r.status === "fulfilled" ? [r.value] : []));
    },
    onSuccess: (_data, vars) => {
      vars.accountIds.forEach((accountId) => {
        qc.invalidateQueries({ queryKey: [KEY_PREFIX, accountId] });
      });
    },
  });
}

export type { MassQueueSending } from "./massQueueProgress";

export function useMassQueueProgress(
  accountIds: readonly string[],
  refresh?: { daysBack: number; limit?: number },
): { sending: MassQueueSending[]; dispatch: Dispatch<Action> } {
  const qc = useQueryClient();
  const state = useSyncExternalStore(subscribeMassQueue, getMassQueueSnapshot, () => INITIAL_PROGRESS);
  const scope = useRef({ accountIds, refresh });
  useEffect(() => {
    scope.current = { accountIds, refresh };
  });

  const hasRefresh = !!refresh;
  useEffect(() => {
    if (!hasRefresh) return;
    return eventBus.on("chat_queue_finish", (env) => {
      const action = queueFrameAction(env, "chat_queue_finish", scope.current.accountIds, Date.now());
      const opt = scope.current.refresh;
      if (!action || action.type !== "finished" || !opt) return;
      void refreshAccount(action.accountId, opt.daysBack, opt.limit ?? 100)
        .catch(() => undefined)
        .then(() => qc.invalidateQueries({ queryKey: [KEY_PREFIX, action.accountId] }));
    });
  }, [qc, hasRefresh]);

  const scopeKey = accountIds.join("\n");
  const sending = useMemo(() => {
    if (!scopeKey) return [];
    const allowed = new Set(scopeKey.split("\n"));
    return sendingList(state).filter((q) => allowed.has(q.accountId));
  }, [state, scopeKey]);
  return { sending, dispatch: dispatchMassQueue };
}

export async function cancelMassMessage(
  qc: QueryClient,
  { id, accountId }: { id: MassMessageRow["id"]; accountId: string },
): Promise<unknown> {
  const res = await relay.delete(`/api/of/v2/messages/queue/${id}`, { accountId });
  patchRowInCaches(qc, accountId, id);
  qc.invalidateQueries({ queryKey: [KEY_PREFIX, accountId] });
  return res;
}

export function useCancelMassMessage() {
  const qc = useQueryClient();
  return useMutation<unknown, Error, { id: MassMessageRow["id"]; accountId: string }>({
    mutationFn: (vars) => cancelMassMessage(qc, vars),
  });
}

function patchRowInCaches(qc: QueryClient, accountId: string, queueId: MassMessageRow["id"]): void {
  qc.setQueriesData<CreatorMassPage>({ queryKey: [KEY_PREFIX, accountId] }, (page) => page && {
    ...page,
    rows: page.rows.map((r) =>
      r.id === queueId
        ? { ...r, isCanceled: true, canUnsend: false, unsendSeconds: 0 }
        : r,
    ),
  });
}
