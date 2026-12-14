"use client";


import { Lock } from "lucide-react";

import { cn } from "@/lib/utils";

export const DEMO_FAN = "Scripted demo fan, not an AI fan";

export function DemoBanner({ cap, left, compact, className }: {
  cap: number | null;
  left?: number;
  compact?: boolean;
  className?: string;
}) {
  if (compact) {
    return (
      <div role="note" aria-label="Demo only"
        className={cn("flex items-center gap-2 border-b border-warn/30 bg-warn/10 px-4 py-1.5 text-xs text-fg", className)}>
        <span className="shrink-0 rounded-full bg-warn px-2 py-0.5 text-xs font-semibold uppercase tracking-wide text-black">Demo only</span>
        <span className="min-w-0 flex-1 truncate">
          {DEMO_FAN}. A preview of Training Mode; the full version is available on request.
        </span>
        {cap !== null && left !== undefined && (
          <span className="shrink-0 font-semibold text-warn">{left} of {cap} messages left</span>
        )}
      </div>
    );
  }
  return (
    <aside role="note" aria-label="Demo only"
      className={cn("flex gap-3 rounded-2xl border border-warn/40 bg-warn/10 p-4 text-left", className)}>
      <Lock aria-hidden className="mt-0.5 size-5 shrink-0 text-warn" />
      <div className="flex flex-col gap-1">
        <p className="m-0 font-semibold">
          <span className="mr-2 rounded-full bg-warn px-2 py-0.5 text-xs font-semibold uppercase tracking-wide text-black">Demo only</span>
          This is a preview of Training Mode, not the full version.
        </p>
        <p className="m-0 text-sm opacity-80">
          The fans here are scripted demo replies, not the AI fans.{" "}
          {cap !== null ? `Each practice chat stops after ${cap} messages, and the` : "The"} detailed report is locked.
          The full version, with AI fans, unlimited chats and the complete
          report, is available on request.
        </p>
      </div>
    </aside>
  );
}

export function DemoLimit({ cap }: { cap: number }) {
  return (
    <div role="status" className="shrink-0 border-t border-warn/30 bg-warn/10 px-5 py-4 text-sm text-fg">
      <p className="m-0 flex items-center gap-2 font-semibold"><Lock aria-hidden className="size-4 text-warn" />Demo limit reached</p>
      <p className="m-0 mt-1 text-fg-dim">
        This preview stops after {cap} messages. Use End and Score to see your preview report. The full version has no
        limit.
      </p>
    </div>
  );
}
