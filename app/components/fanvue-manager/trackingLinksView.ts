import type { FanvueTrackingLink } from "@/lib/fanvueReads";

import { localDay } from "./fanvueDays";
import type { ListView } from "./fanvueListView";

export const TRACK_SORTS = ["newest", "clicks", "subscribers", "earnings"] as const;
export type TrackSort = (typeof TRACK_SORTS)[number];
export type TrackView = ListView<null, "all", TrackSort>;

export const TRACK_INITIAL: TrackView = { tab: null, filter: "all", search: "", sort: "newest", range: null, cursor: null };

export const conversion = (l: Pick<FanvueTrackingLink, "clicks" | "subscribers">): number | null =>
  l.clicks > 0 ? l.subscribers / l.clicks : null;

const KEY: Record<Exclude<TrackSort, "newest">, (l: FanvueTrackingLink) => number> = {
  clicks: (l) => l.clicks,
  subscribers: (l) => l.subscribers,
  earnings: (l) => l.earnings_cents ?? -Infinity,
};

export const earnedTotal = (links: readonly Pick<FanvueTrackingLink, "earnings_cents">[]): number | null =>
  links.every((l) => l.earnings_cents != null) ? links.reduce((s, l) => s + (l.earnings_cents ?? 0), 0) : null;

export function selectLinks(links: FanvueTrackingLink[], v: TrackView): FanvueTrackingLink[] {
  const r = v.range;
  return links
    .filter((l) => {
      if (!r) return true;
      if (!l.created_at) return false;
      const day = localDay(new Date(l.created_at));
      return day >= r.from && day <= r.to;
    })
    .sort((a, b) => {
      const newest = (b.created_at ?? "").localeCompare(a.created_at ?? "");
      if (v.sort === "newest") return newest;
      return KEY[v.sort](b) - KEY[v.sort](a) || newest;
    });
}
