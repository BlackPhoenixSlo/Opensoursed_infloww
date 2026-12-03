"use client";


import { RotateCw } from "lucide-react";

import { IfButton } from "@/components/ui/infloww";
import { useStatsRefresh } from "@/hooks/useStats";
import { cn } from "@/lib/utils";

export default function StatsRefreshButton() {
  const { refresh, busy } = useStatsRefresh();
  return (
    <IfButton
      aria-label="Refresh"
      className="w-8 border-transparent bg-nav-surface px-0 text-nav-fg-active"
      onClick={refresh}
      disabled={busy}
      title={busy ? "Refreshing…" : "Re-fetch all stats now"}
    >
      <RotateCw aria-hidden className={cn("h-4 w-4", busy && "animate-spin")} />
    </IfButton>
  );
}
