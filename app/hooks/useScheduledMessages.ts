"use client";


import { useMutation, useQueries, useQueryClient } from "@tanstack/react-query";

import { relay, type OFScheduledMessage } from "@/lib/relay";

import { scheduledRows, type SchedulesResp } from "./scheduledRows";

const KEY_PREFIX = "scheduled";

export const TZ = (typeof Intl !== "undefined" && Intl.DateTimeFormat().resolvedOptions().timeZone) || "UTC";

function rangeParams(): string {
  const today = new Date();
  const oneYear = new Date();
  oneYear.setFullYear(today.getFullYear() + 1);
  const fmt = (d: Date) => {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  };
  // Local-time dates: toISOString would drift a day near midnight against the time_zone hint.
  return `limit=50&publish_date=${fmt(today)}&publish_date_end=${fmt(oneYear)}&time_zone=${encodeURIComponent(TZ)}`;
}

export function useScheduledMessages(accountIds: string[]) {
  const queries = useQueries({
    queries: accountIds.map((accountId) => ({
      queryKey: [KEY_PREFIX, accountId],
      queryFn: async (): Promise<OFScheduledMessage[]> => {
        const resp = await relay.get<SchedulesResp>(
          // /schedules is the source; the older /messages/queue returns stale or empty data for sends scheduled via the new web flow.
          `/api/of/v2/schedules?${rangeParams()}`,
          { accountId },
        );
        const { rows, incomplete } = scheduledRows(resp, accountId);
        if (incomplete) throw new Error(`scheduled list for ${accountId} is incomplete`);
        return rows;
      },
      staleTime: 30 * 1000,
      refetchOnWindowFocus: false,
    })),
  });

  const rows = queries
    .flatMap((q) => q.data ?? [])
    .sort((a, b) => {
      const ta = a.scheduledDate ? new Date(a.scheduledDate).getTime() : Infinity;
      const tb = b.scheduledDate ? new Date(b.scheduledDate).getTime() : Infinity;
      return ta - tb;
    });

  const isLoading = queries.some((q) => q.isLoading);
  const isFetching = queries.some((q) => q.isFetching);
  const error = queries.find((q) => q.error)?.error as Error | undefined;

  return { rows, isLoading, isFetching, error, queries };
}

export function useCancelScheduled() {
  const qc = useQueryClient();
  return useMutation<unknown, Error, { id: string; accountId: string; type?: string }>({
    mutationFn: ({ id, accountId, type }) =>
      relay.delete(`/api/of/v2/messages/queue/${encodeURIComponent(id)}${type ? `?type=${encodeURIComponent(type)}` : ""}`, { accountId }),
    onSuccess: (_data, { accountId }) =>
      qc.invalidateQueries({ queryKey: [KEY_PREFIX, accountId] }),
  });
}
