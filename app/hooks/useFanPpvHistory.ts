"use client";


import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { relay } from "@/lib/relay";
import { type FanId } from "@/lib/fanId";

export interface PpvHistoryItem {
  transaction_id: number;
  message_id: number | null;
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
  const [lastSuccess, setLastSuccess] = useState<{ accountId: string | null; fanId: FanId | null; limit: number; data: PpvHistoryResp } | null>(null);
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
  const { data, isPlaceholderData } = query;
  const previous = lastSuccess?.accountId === accountId && lastSuccess.fanId === fanId ? lastSuccess : null;
  if (data && !isPlaceholderData && (data !== previous?.data || limit !== previous.limit)) {
    setLastSuccess({ accountId, fanId, limit, data });
  }
  if (query.isError && !data && previous && previous.limit < limit) {
    return { ...query, data: previous.data };
  }
  return query;
}
