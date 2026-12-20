import type { RosterCountsResp } from "@/hooks/useRosterCounts";

export function mergeRosterCounts(parts: RosterCountsResp[]): RosterCountsResp {
  const nows = parts.flatMap((p) => p.now ?? []);
  const watched = parts.filter((p) => p.watch);
  const watch: NonNullable<RosterCountsResp["watch"]> = {};
  for (const p of watched) {
    for (const [id, w] of Object.entries(p.watch!)) if (!(id in watch) || p.counts?.[id]) watch[id] = w;
  }
  return {
    counts: Object.assign({}, ...parts.map((p) => p.counts ?? {})),
    ...(nows.length ? { now: Math.max(...nows) } : {}),
    ...(watched.length ? { watch } : {}),
  };
}

export type FullAiByCell = Record<string, string[]>;

export function keepFullAi(
  reads: readonly { cell: string; full_ai?: string[] }[],
  last: Readonly<FullAiByCell> | undefined,
): { byCell: FullAiByCell; full_ai?: string[] } {
  const byCell: FullAiByCell = {};
  for (const { cell, full_ai } of reads) {
    const kept = full_ai ?? last?.[cell];
    if (kept) byCell[cell] = kept;
  }
  const lists = Object.values(byCell);
  return lists.length ? { byCell, full_ai: [...new Set(lists.flat())].sort() } : { byCell };
}
