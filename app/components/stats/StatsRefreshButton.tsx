"use client";


import { useState } from "react";
import { RotateCw } from "lucide-react";

import { IfButton } from "@/components/ui/infloww";
import { useStatsRefresh } from "@/hooks/useStats";
import { cn } from "@/lib/utils";

export default function StatsRefreshButton() {
  const refresh = useStatsRefresh();
  const [busy, setBusy] = useState(false);
  return (
    <IfButton
      aria-label="Refresh"
      className="w-8 border-transparent bg-nav-surface px-0 text-nav-fg-active"
      onClick={() => {
        setBusy(true);
        void refresh().finally(() => setBusy(false));
      }}
      disabled={busy}
      title={busy ? "Refreshing…" : "Re-fetch all stats now"}
    >
      <RotateCw aria-hidden className={cn("h-4 w-4", busy && "animate-spin")} />
    </IfButton>
  );
}
