"use client";

import { Clock } from "lucide-react";

import { useNow } from "@/components/DeployNotice";
import { BRAND_NAME } from "@/lib/brand";
import { fmtCountdown, useDeployNotice, useUpdatingBanner } from "@/lib/deployNotice";
import { cn } from "@/lib/utils";

export function UpdatingBanner({ className }: { className?: string }) {
  const shown = useUpdatingBanner();
  const n = useDeployNotice();
  const soon = n.phase === "pre" && !n.open;
  const now = useNow(soon);
  if (!shown) return null;
  if (soon) {
    const left = n.until - now;
    return (
      <div
        role="status"
        data-updating-banner
        className={cn("mx-3 mb-2 h-10 px-3 rounded-lg bg-accent/[14%] flex items-center gap-2 text-xs sm:text-sm text-fg", className)}
      >
        <Clock className="h-4 w-4 shrink-0 text-accent-fg" aria-hidden />
        <span className="flex-1 min-w-0 truncate">
          {left > 0
            ? <>{BRAND_NAME} is updating in <span className="font-medium tabular-nums">{fmtCountdown(left)}</span></>
            : <>{BRAND_NAME} is updating now</>}
          <span className="text-fg/70"> — back in about 5 minutes.</span>
          <span className="hidden sm:inline text-fg/70"> Sending pauses during the update.</span>
        </span>
      </div>
    );
  }
  return (
    <div
      role="status"
      data-updating-banner
      className={cn("mx-3 mb-2 h-10 px-3 rounded-lg bg-warn/[14.5%] flex items-center text-xs sm:text-sm text-warn [html[data-theme=light]_&]:text-[#8a4210]", className)}
    >
      <span className="flex-1 min-w-0 truncate">
        {BRAND_NAME} is updating — please wait about 5 minutes.
        <span className="hidden sm:inline"> Retry any failed message once it&apos;s back.</span>
      </span>
    </div>
  );
}
