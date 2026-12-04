import { partialCellsLabel } from "@/lib/cellStats";

export function PartialCells({ cells, className = "text-sm" }: { cells?: string[]; className?: string }) {
  if (!cells?.length) return null;
  return <p role="status" className={`text-fg-dim ${className}`}>{partialCellsLabel(cells)}</p>;
}
