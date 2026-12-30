"use client";


import { useQuery, useQueryClient } from "@tanstack/react-query";

import { relay } from "@/lib/relay";
import { type FanId } from "@/lib/fanId";

export interface PpvHistoryItem {
  transaction_id: number;
  message_id: FanId | null;
  price_cents: number;
  net_cents: number | null;
  fee_cents: number | null;
  vat_cents: number | null;
  purchased_at: string | null;
  sent_at: string | null;
  sent_by_employee_id: number | null;
  employee_name: string | null;
  employee_color: string | null;
}

export interface SpendEvent {
  kind: string;
  cents: number | null;
  at: string | null;
}

export interface PpvHistorySummary {
  count: number;
  max_cents: number;
  avg_cents: number;
  tips_cents: number;
  tips_count?: number;
  messages_cents: number;
  posts_cents: number;
  total_cents: number;
  last?: SpendEvent | null;
  highest?: SpendEvent | null;
}

export interface PpvHistoryResp {
  items: PpvHistoryItem[];
  summary: PpvHistorySummary;
  currency: string | null;
}

export function useFanPpvHistory(
  accountId: string | null,
  fanId: FanId | null,
  limit = 12,
) {
  const qc = useQueryClient();
  const query = useQuery<PpvHistoryResp>({
    queryKey: ["fan-ppv-history", accountId, fanId, limit] as const,
    enabled: !!accountId && fanId != null,
    queryFn: () =>
      relay.get<PpvHistoryResp>(
        `/admin/fans/${accountId}/${fanId}/ppv-history?limit=${limit}`,
      ),
    placeholderData: (prev, prevQuery) =>
      prevQuery?.queryKey[1] === accountId && prevQuery?.queryKey[2] === fanId ? prev : undefined,
    staleTime: 60 * 1000,
    refetchOnWindowFocus: true,
  });
  if (query.isError && !query.data && accountId && fanId != null) {
    const best = qc.getQueriesData<PpvHistoryResp>({ queryKey: ["fan-ppv-history", accountId, fanId] })
      .reduce<[number, PpvHistoryResp] | null>((acc, [k, d]) =>
        d && typeof k[3] === "number" && k[3] < limit && (!acc || k[3] > acc[0]) ? [k[3], d] : acc, null);
    if (best) return { ...query, data: best[1] };
  }
  return query;
}
