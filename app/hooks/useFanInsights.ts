"use client";


import { useMemo } from "react";
import { type QueryClient, useQuery } from "@tanstack/react-query";

import { cellMode } from "@/lib/cellFlag";
import { mergeFanInsights, readFanInsightsCells } from "@/lib/cellReads";
import { relay } from "@/lib/relay";
import { type FanId } from "@/lib/fanId";

export interface FanInsights {
  spending_power: {
    label: string;
    spend_30d_cents: number;
    population: number;
  };
  chargeback_risk: {
    label: string | null;
    pct: number | null;
    paid_cents: number;
    reversed_cents: number;
    currency: string | null;
  };
  total_spend_cents?: number | null;
  ppv_recent: {
    count: number;
    bought: number;
    unbought_streak?: number;
    buy_rate_pct: number | null;
    highest_cents: number | null;
    lowest_cents: number | null;
    currency: string | null;
  };
}

export function fanInsightsQueryOptions(accountId: string | null, fanId: FanId | null) {
  return {
    queryKey: ["fan-insights", accountId, fanId] as const,
    queryFn: () => relay.get<FanInsights>(`/admin/fans/${accountId}/${fanId}/insights`),
    staleTime: 60 * 1000,
  };
}

export function fanInsightsCellsQueryOptions(accountId: string | null, fanId: FanId | null, currency: string | null | undefined) {
  return {
    queryKey: ["fan-insights", accountId, fanId, "cells", currency ?? null] as const,
    queryFn: () => readFanInsightsCells(fanId!, currency!),
    staleTime: 60 * 1000,
    retry: false,
  };
}

export async function prefetchFanInsights(qc: QueryClient, accountId: string, fanId: FanId): Promise<void> {
  await qc.prefetchQuery(fanInsightsQueryOptions(accountId, fanId));
  const currency = qc.getQueryData<FanInsights>(["fan-insights", accountId, fanId])?.chargeback_risk?.currency;
  if (currency && cellMode()) void qc.prefetchQuery(fanInsightsCellsQueryOptions(accountId, fanId, currency));
}

export function useFanInsights(accountId: string | null, fanId: FanId | null, enabled = true) {
  const on = enabled && !!accountId && fanId != null;
  const local = useQuery<FanInsights>({
    ...fanInsightsQueryOptions(accountId, fanId),
    enabled: on,
    refetchOnWindowFocus: true,
  }).data;
  const currency = local?.chargeback_risk?.currency;
  const cells = useQuery({
    ...fanInsightsCellsQueryOptions(accountId, fanId, currency),
    enabled: on && !!currency && cellMode(),
    refetchOnWindowFocus: true,
  }).data;
  return { data: useMemo(() => local && mergeFanInsights(local, cells), [local, cells]) };
}
