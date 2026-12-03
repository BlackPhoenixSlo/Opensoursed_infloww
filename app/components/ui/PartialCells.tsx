export function PartialCells({ cells, className = "text-sm" }: { cells?: string[]; className?: string }) {
  if (!cells?.length) return null;
  return <p className={`text-fg-dim ${className}`}>Partial data · {cells.join(", ")} unavailable</p>;
}
