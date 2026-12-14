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

export function pageKey(url: string, pageKind?: Leak["page_kind"]): string {
  try {
    const u = new URL(url);
    for (const k of pageKind === "numbered" ? ["page", "p", "pg"] : ["page", "pg"]) u.searchParams.delete(k);
    const path = u.pathname
      .replace(/\/+$/, "")
      .replace(pageKind === "numbered" ? /\/(page\/)?\d+$/i : /\/page\/\d+$/i, "");
    return `${u.hostname.replace(/^www\./, "")}${path}${u.search}`;
  } catch {
    return url;
  }
}

export function spread(leaks: Pick<Leak, "url" | "leak_site" | "page_kind">[]): { sites: number; pages: number; search: number } {
  const real = leaks.filter((l) => l.page_kind !== "search");
  return { sites: topSites(real, 0).sites, pages: new Set(real.map((l) => pageKey(l.url, l.page_kind))).size, search: leaks.length - real.length };
}

export type NumberLine = { total: string; fresh: string | null; live: number | null; spread?: string };

const isLeak = (x: unknown): x is Pick<Leak, "url" | "leak_site" | "page_kind"> =>
  !!x && typeof x === "object" && typeof (x as Leak).url === "string" && typeof (x as Leak).leak_site === "string";

export function numberLine(counts: ListCounts | null, listed: unknown[] | null, more: boolean): NumberLine | null {
  if (!counts && !listed) return null;
  const today = counts?.newToday;
  const loaded = listed?.length ?? 0;
  const staleTotal = counts && more && pillTotal(counts) < loaded;
  const rows = (listed ?? []).filter(isLeak);
  const x = rows.length ? spread(rows) : null, plus = more ? "+" : "";
  return {
    ...(x ? { spread: `on ${x.sites}${plus} ${x.sites === 1 ? "site" : "sites"} · ${x.pages}${plus} ${x.pages === 1 ? "page" : "pages"}` } : {}),
    total: foundCount(staleTotal ? null : counts, loaded, more),
    fresh: today && today.n > 0 ? `+${today.n}${today.partial ? "+" : ""} new` : null,
    live: counts ? counts.live : null,
  };
}

export const numberLineShown = (counts: ListCounts | null, listed: unknown[] | null, checked: boolean): boolean =>
  checked || (listed?.length ?? 0) > 0 || (counts !== null && pillTotal(counts) > 0);
