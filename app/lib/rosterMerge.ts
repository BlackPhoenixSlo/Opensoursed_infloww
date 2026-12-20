import type { RosterCountsResp } from "@/hooks/useRosterCounts";

export function mergeRosterCounts(parts: RosterCountsResp[]): RosterCountsResp {
  const nows = parts.flatMap((p) => p.now ?? []);
  const watched = parts.filter((p) => p.watch);
  const watch: NonNullable<RosterCountsResp["watch"]> = {};
  for (const p of watched) {
    for (const [id, w] of Object.entries(p.watch!)) if (!(id in watch) || p.counts?.[id]) watch[id] = w;
  }
  const fullAi = [...new Set(parts.flatMap((p) => p.full_ai ?? []))].sort();
  return {
    counts: Object.assign({}, ...parts.map((p) => p.counts ?? {})),
    ...(nows.length ? { now: Math.max(...nows) } : {}),
    ...(watched.length ? { watch } : {}),
    ...(fullAi.length ? { full_ai: fullAi } : {}),
  };
}
