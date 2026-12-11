"use client";

import { useRef } from "react";
import { Clock } from "lucide-react";

import { useScopeAccountId } from "@/contexts/ScopeContext";
import { useNow } from "@/hooks/useNow";
import { useRootAttr } from "@/hooks/useRootAttr";
import { useUpdateWait } from "@/hooks/useVisibleWait";
import { BRAND_NAME } from "@/lib/brand";
import { cellMode } from "@/lib/cellFlag";
import { fmtCountdown, useDeployNotice, useUpdatingBanner } from "@/lib/deployNotice";
import { cn } from "@/lib/utils";

export function UpdatingBanner({ className }: { className?: string }) {
  const shown = useUpdatingBanner();
  const n = useDeployNotice();
  const soon = n.phase === "pre" && !n.open;
  const now = useNow(soon && n.countingDown);
  const ref = useRef<HTMLDivElement>(null);
  useUpdateWait(!shown ? null : soon ? "wait.update.banner" : "wait.update.unreachable", ref, useScopeAccountId());
  useRootAttr("data-root-updating", shown);
  if (!shown) return null;
  if (soon) {
    const left = n.countingDown ? n.until - now : 0;
    return (
      <div
        ref={ref}
        role="status"
        data-updating-banner
        className={cn("mx-3 mb-2 h-10 px-3 rounded-lg bg-accent/[14%] flex items-center gap-2 text-xs sm:text-sm text-fg", className)}
      >
        <Clock className="h-4 w-4 shrink-0 text-accent-fg" aria-hidden />
        <span className="flex-1 min-w-0 truncate">
          {left > 0
            ? <>{BRAND_NAME} is updating in <span className="font-medium tabular-nums">{fmtCountdown(left)}</span></>
            : <>{BRAND_NAME} is updating now</>}
          <span className="hidden sm:inline text-fg/70">{cellMode() ? " Sends queue and go out when the update ends." : " Sends may fail during the restart."}</span>
        </span>
      </div>
    );
  }
  return (
    <div
      ref={ref}
      role="status"
      data-updating-banner
      className={cn("mx-3 mb-2 h-10 px-3 rounded-lg bg-warn/[14.5%] flex items-center text-xs sm:text-sm text-warn [html[data-theme=light]_&]:text-[#8a4210]", className)}
    >
      <span className="flex-1 min-w-0 truncate">
        {BRAND_NAME} is updating — {cellMode() ? "sends queue and go out when the update ends." : "back shortly."}
      </span>
    </div>
  );
}
