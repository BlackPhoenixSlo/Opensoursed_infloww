import { roundRobin, type Tile } from "./leakPreview";
import { foundCount, siteParts } from "./leakTable";
import type { Leak, LeakPill, ListCounts } from "./leakView";

export const HERO_MIN = 3;
export const DESK_SLOTS = 8;
export const PHONE_SLOTS = 6;
export const TOP_SITES = 5;

const RANK: Record<LeakPill, number> = { live: 0, cached: 1, listed: 2, gone: 3, not_checked: 4 };

const host = (site: string) => siteParts(`https://${site}`, site).host;

const byRank = (a: Tile, b: Tile) => RANK[a.pill] - RANK[b.pill];

export const heroTiles = (tiles: Tile[], slots = DESK_SLOTS): Tile[] =>
  roundRobin([...tiles].sort(byRank), (t) => host(t.site)).flatMap((round) => round.sort(byRank)).slice(0, slots);

export function moreLabel(total: number, slots: number, more: boolean): string | null {
  const n = total > slots ? total - (slots - 1) : 0;
  return n > 0 ? `+${n}${more ? "+" : ""} more` : null;
}


export const legendPills = (tiles: Pick<Tile, "pill">[]): LeakPill[] => {
  const seen = new Set(tiles.map((t) => t.pill));
  return seen.size && [...seen].some((p) => p !== "live")
    ? (Object.keys(RANK) as LeakPill[]).filter((p) => seen.has(p)) : [];
};

export type SiteCount = { site: string; n: number };

export function topSites(leaks: Pick<Leak, "leak_site">[], max = TOP_SITES): { top: SiteCount[]; sites: number } {
  const tally = new Map<string, number>();
  for (const l of leaks) tally.set(host(l.leak_site), (tally.get(host(l.leak_site)) ?? 0) + 1);
  const all = [...tally].map(([site, n]) => ({ site, n })).sort((a, b) => b.n - a.n || a.site.localeCompare(b.site));
  return { top: all.slice(0, max), sites: all.length };
}

export type NumberLine = { total: string; fresh: string | null; live: number | null };

export function numberLine(counts: ListCounts | null, listed: unknown[] | null, more: boolean): NumberLine | null {
  if (!counts && !listed) return null;
  const today = counts?.newToday;
  return {
    total: foundCount(counts, listed?.length ?? 0, more),
    fresh: today && today.n > 0 ? `+${today.n}${today.partial ? "+" : ""} new` : null,
    live: counts ? counts.live : null,
  };
}

export const clock = (s: number): string => {
  const t = Math.max(0, Math.round(s));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
};
