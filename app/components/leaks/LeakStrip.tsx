import { cn } from "@/lib/utils";

import type { StripCell } from "./leakView";

const DOT: Partial<Record<StripCell["key"], string>> = { new: "bg-info", back: "bg-pink" };

export function LeakStrip({ cells, className }: { cells: StripCell[]; className?: string }) {
  return (
    <dl aria-label="Counts" className={cn("grid min-w-0 grid-cols-2 overflow-hidden rounded-[12px] bg-bg-elev-1 sm:grid-cols-4", className)}>
      {cells.map((c, i) => (
        <div key={c.key} data-cell={c.key} className={cn("flex min-w-0 flex-col px-5 py-4 border-border",
          i % 2 === 1 && "border-l", i >= 2 && "max-sm:border-t sm:border-l")}>
          <dt className="flex items-center gap-1.5 text-[14px] text-fg-dim">
            {DOT[c.key] && <span aria-hidden className={cn("h-2 w-2 shrink-0 rounded-full", DOT[c.key])} />}
            {c.label}
          </dt>
          <dd className="mt-1 text-[28px] font-medium leading-9 text-fg tabular-nums">{c.value}</dd>
          <dd className="min-h-[17px] break-words text-[12px] text-muted">{c.sub}</dd>
        </div>
      ))}
    </dl>
  );
}
