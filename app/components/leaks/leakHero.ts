import { foundCount, siteParts } from "./leakTable";
import { pillTotal, type Leak, type ListCounts } from "./leakView";

export const TOP_SITES = 5;

const host = (site: string) => siteParts(`https://${site}`, site).host;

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
  const loaded = listed?.length ?? 0;
  const staleTotal = counts && more && pillTotal(counts) < loaded;
  return {
    total: foundCount(staleTotal ? null : counts, loaded, more),
    fresh: today && today.n > 0 ? `+${today.n}${today.partial ? "+" : ""} new` : null,
    live: counts ? counts.live : null,
  };
}

export const numberLineShown = (counts: ListCounts | null, listed: unknown[] | null, checked: boolean): boolean =>
  checked || (listed?.length ?? 0) > 0 || (counts !== null && pillTotal(counts) > 0);
