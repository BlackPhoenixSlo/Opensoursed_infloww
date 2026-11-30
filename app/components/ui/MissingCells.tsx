import { cn } from "@/lib/utils";

export function MissingCells({ cells, className }: { cells: readonly string[]; className?: string }) {
  if (!cells.length) return null;
  return (
    <p role="status" data-testid="missing-cells" className={cn("text-[11px] text-warn", className)}>
      Missing: Cell {cells.join(", ")} did not answer, so its rows are not shown.
    </p>
  );
}
