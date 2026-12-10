"use client";

import { cn } from "@/lib/utils";

export function PartialMark({ reason, className }: { reason: string; className?: string }) {
  return <span data-partial role="note" aria-label={reason} title={reason} className={cn("text-warn", className)}>*</span>;
}
