"use client";


import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";

import { reportQuery, type ReportQueryParams } from "@/hooks/reportQuery";
import { cellMode } from "@/lib/cellFlag";
import { type CellCursor, pagedAcrossCells, TIPS_LIST } from "@/lib/cellReads";
import type { CellPartial } from "@/lib/cellStats";
import { relay } from "@/lib/relay";
import { useCellListReset } from "@/hooks/useCellListReset";
import { type FanId } from "@/lib/fanId";

export interface TipsListFan {
  username: string | null;
  display_name: string | null;
  avatar_url: string | null;
}

export interface TipsListRow {
  transaction_id: number;
  account_id: string;
  fan_id: FanId | null;
  fan: TipsListFan;
  amount_cents: number;
  occurred_at: string | null;
  message_id: number | null;
  tip_note: string | null;
  attributed_employee_id: number | null;
  attributed_employee_name: string | null;
  attribution_source: "tip_message" | null;
}

export interface TipsListPage extends CellPartial {
  rows: TipsListRow[];
  limit: number;
  next_before_id: number | null;
  next?: CellCursor | null;
  reset?: true;
}

export interface UseTipsListParams extends ReportQueryParams {
  fan_query?: string | null;
  limit?: number;
}

export function buildTipsListQuery(params: UseTipsListParams, beforeId: number | null, csv = false): string {
  const qs = reportQuery(params);
  if (params.fan_query && params.fan_query.length >= 2) {
    qs.set("fan_query", params.fan_query);
  }
  if (csv) {
    qs.set("format", "csv");
    return qs.toString();
  }
  qs.set("limit", String(params.limit ?? 50));
  if (beforeId != null) qs.set("before_id", String(beforeId));
  return qs.toString();
}

export function useTipsList(params: UseTipsListParams) {
  const enabled = !!params.from && !!params.to;

  const queryKey = [
    "tips-list",
    params.from,
    params.to,
    params.account_id ?? null,
    params.employee_id ?? null,
    params.fan_query && params.fan_query.length >= 2 ? params.fan_query : null,
    params.limit ?? 50,
  ];
  const q = useInfiniteQuery<TipsListPage>({
    queryKey,
    enabled,
    initialPageParam: null as number | null,
    queryFn: ({ pageParam }) => cellMode() && !params.account_id
      ? pagedAcrossCells<TipsListRow>("/admin/tips-list", TIPS_LIST, new URLSearchParams(buildTipsListQuery(params, null)),
        pageParam as CellCursor | null).then(({ rows, next, failedCells, reset }) => ({ rows, next, limit: params.limit ?? 50, next_before_id: null, ...(failedCells ? { failedCells } : {}), ...(reset ? { reset } : {}) }))
      : relay.get<TipsListPage>(
        `/admin/tips-list?${buildTipsListQuery(params, pageParam as number | null)}`,
      ),
    getNextPageParam: (lastPage) => lastPage.next ?? lastPage.next_before_id ?? undefined,
    staleTime: 30_000,
    gcTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
    maxPages: 20,
    placeholderData: keepPreviousData,
  });
  return Object.assign(q, { restart: useCellListReset(queryKey, q.data?.pages) });
}
