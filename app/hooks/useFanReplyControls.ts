"use client";

import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { compareFanIds, type FanId } from "@/lib/fanId";
import { ssePoll } from "@/lib/events";
import { relay, type OFChatItem } from "@/lib/relay";

export type FanReplyMode = "rules" | "ai" | "human";
export type FanReplyState = "on" | "off" | "unknown";
export interface FanReplyStatus {
  mode: FanReplyMode;
  state: FanReplyState;
  reason: string | null;
  spend_cents: number | null;
  version: number;
}
type Batch = { fans: Record<string, FanReplyStatus>; can_edit: boolean; can_ai: boolean };
export const FAN_REPLY_BATCH = 200;
export const fanReplyKey = (accountId: string, fanId: FanId) => `${accountId}:${fanId}`;

function statusQuery(accountId: string, ids: string) {
  return {
    queryKey: ["fan-replies", accountId, ids] as const,
    queryFn: () => relay.get<Batch>(
      `/admin/fan-replies/${encodeURIComponent(accountId)}?ids=${encodeURIComponent(ids)}`, { accountId },
    ),
    staleTime: 10_000,
    refetchInterval: ssePoll(60_000, 30_000),
    retry: false,
  };
}

export function useFanReplyStatus(accountId: string, fanId: FanId) {
  return useQuery(statusQuery(accountId, String(fanId)));
}

export function useFanReplyStatuses(rows: OFChatItem[], fallbackAccount: string | null, enabled: boolean) {
  const grouped = new Map<string, Set<string>>();
  if (enabled) {
    for (const row of rows) {
      const accountId = row.__accountId ?? fallbackAccount;
      if (!accountId) continue;
      if (!grouped.has(accountId)) grouped.set(accountId, new Set());
      grouped.get(accountId)!.add(String(row.withUser.id));
    }
  }
  const requests = Array.from(grouped).flatMap(([accountId, set]) => {
    const ids = Array.from(set).sort(compareFanIds);
    const queries = [];
    for (let i = 0; i < ids.length; i += FAN_REPLY_BATCH) {
      queries.push(statusQuery(accountId, ids.slice(i, i + FAN_REPLY_BATCH).join(",")));
    }
    return queries;
  });
  const results = useQueries({ queries: requests });
  const fans = new Map<string, FanReplyStatus>();
  const editable = new Set<string>();
  const aiEditable = new Set<string>();
  results.forEach((result, i) => {
    if (!result.data) return;
    const accountId = requests[i].queryKey[1];
    if (result.data.can_edit) editable.add(accountId);
    if (result.data.can_ai) aiEditable.add(accountId);
    for (const [fanId, status] of Object.entries(result.data.fans ?? {})) {
      fans.set(fanReplyKey(accountId, fanId), status);
    }
  });
  return { fans, editable, aiEditable, pending: results.some((q) => q.isPending), failed: results.some((q) => q.isError) };
}

export function useSaveFanReplyControls(accountId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { mode: FanReplyMode; fans: { fan_id: string; version: number }[] }) =>
      relay.put<{ changed: number }>(`/admin/fan-replies/${encodeURIComponent(accountId)}`, body, { accountId }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["fan-replies", accountId] }),
  });
}
