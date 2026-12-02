"use client";

import { useQuery } from "@tanstack/react-query";

import type { IngestHealthResp } from "@/hooks/useStats";
import { cellMode } from "@/lib/cellFlag";
import { eachCellSettled } from "@/lib/cellMap";
import { PAY_SCOPE, payFreshness, payFreshnessText, type CellHealth } from "@/lib/payFreshness";
import { relay } from "@/lib/relay";
import { cn } from "@/lib/utils";

export default function PayFreshness() {
  const on = cellMode();
  const q = useQuery<CellHealth[]>({
    queryKey: ["shifts", "pay-freshness"],
    queryFn: () => eachCellSettled((cell) => relay.get<IngestHealthResp>(
      "/admin/ingest/transactions/health", { cellId: cell, priority: "background" })),
    enabled: on,
    staleTime: 30_000,
    // eslint-disable-next-line local/no-fixed-polling -- ingest staleness grows with time, no event when a feed goes quiet
    refetchInterval: 60_000,
  });
  if (!on) return null;
  const f = q.data ? payFreshness(q.data) : null;
  const warn = f ? !f.healthy : q.isError;
  return (
    <p role={warn ? "alert" : "status"} className={cn("text-xs", warn ? "text-warn" : "text-fg-dim")}>
      {f ? payFreshnessText(f) : PAY_SCOPE}
    </p>
  );
}
