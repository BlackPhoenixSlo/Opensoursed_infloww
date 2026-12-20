import { IfButton } from "@/components/ui/ifControls";
import { type CellPartial, partialCellsLabel } from "@/lib/cellStats";

export function retryFailed(...reads: { data?: CellPartial | null; refetch: () => unknown }[]): () => void {
  return () => {
    for (const r of reads) if (r.data?.failedCells?.length) void r.refetch();
  };
}

export function PartialCells({ cells, className = "text-sm", onRetry }: { cells?: string[]; className?: string; onRetry?: () => void }) {
  if (!cells?.length) return null;
  return (
    <p role="status" className={`text-fg-dim ${className}`}>
      {partialCellsLabel(cells)}
      {onRetry && <IfButton variant="link" className="ml-2 h-auto" onClick={onRetry}>Retry</IfButton>}
    </p>
  );
}
