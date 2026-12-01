"use client";

import { useQuery } from "@tanstack/react-query";

import type { IngestHealthResp } from "@/hooks/useStats";
import { cellMode } from "@/lib/cellFlag";
import { eachCell } from "@/lib/cellMap";
import { payFreshness, payFreshnessText, type CellHealth } from "@/lib/payFreshness";
import { relay } from "@/lib/relay";
import { cn } from "@/lib/utils";

export default function PayFreshness() {
  const on = cellMode();
  const q = useQuery<CellHealth[]>({
    queryKey: ["shifts", "pay-freshness"],
    queryFn: () => eachCell((cell) => relay.get<IngestHealthResp>("/admin/ingest/transactions/health", { cellId: cell, priority: "background" })
      .then((value): CellHealth => ({ cell, ok: true, value }), (): CellHealth => ({ cell, ok: false }))),
    enabled: on,
    staleTime: 30_000,
    // eslint-disable-next-line local/no-fixed-polling -- ingest staleness grows with time, no event when a feed goes quiet
    refetchInterval: 60_000,
  });
  if (!on || !q.data) return null;
  const f = payFreshness(q.data);
  return (
    <p role={f.final ? "status" : "alert"} className={cn("text-xs", f.final ? "text-fg-dim" : "text-warn")}>
      {payFreshnessText(f)}
    </p>
  );
}
