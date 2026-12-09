"use client";

import type { ReactNode } from "react";

import { NotAvailable } from "@/components/shell/NotAvailable";
import { useFlags } from "@/components/shell/useFlags";
import { TableSkeleton } from "@/components/ui/Skeleton";

export function FanvueManagerShell({ children }: { children: ReactNode }) {
  const flags = useFlags();
  return (
    <div data-testid="fanvue-manager" className="min-h-[calc(100dvh-var(--shell-top,56px))] bg-bg">
      {!flags ? <div className="p-4"><TableSkeleton rows={6} /></div>
        : !flags.fanvue_manager ? <NotAvailable label="Fanvue Manager" />
          : children}
    </div>
  );
}
