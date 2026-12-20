import type { RosterCount, RosterCountsResp } from "@/hooks/useRosterCounts";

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

export type CountsByCell = Record<string, string[]>;

export function keepCounts(
  reads: readonly { cell: string; counts?: Record<string, RosterCount> }[],
  last: Readonly<CountsByCell> | undefined,
  lastCounts: Readonly<Record<string, RosterCount>> | undefined,
): { byCell: CountsByCell; kept: Record<string, RosterCount> } {
  const byCell: CountsByCell = {};
  const kept: Record<string, RosterCount> = {};
  for (const { cell, counts } of reads) {
    const ids = counts ? Object.keys(counts) : (last?.[cell] ?? []).filter((id) => lastCounts?.[id]);
    if (!counts) for (const id of ids) kept[id] = lastCounts![id];
    if (ids.length) byCell[cell] = ids;
  }
  return { byCell, kept };
}
