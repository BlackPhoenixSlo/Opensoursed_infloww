import { parseUtc } from "@/lib/format";

import { leakKind, type LeakKind } from "./leakTable";
import type { Leak, LeakPill } from "./leakView";
import type { Removal } from "./removalOffer";

export const SLIDER_START = 50;
export const SLIDER_LIVE = 100;
export const SLIDER_STEP = 10;
export const GONE_MAX = 4;

export function sliderText(pos: number): string {
  if (pos >= 100) return "Live today";
  if (pos <= 0) return "Removed";
  return `${pos}% live today, ${100 - pos}% removed`;
}

export type PreviewLeak = { leak_id: string; leak_site: string; kind: string; title: string; first_seen_at: string; pill: LeakPill };

export const asPreviewLeak = (x: unknown): PreviewLeak | null => {
  if (!x || typeof x !== "object") return null;
  const o = x as Record<string, unknown>;
  return ["leak_id", "leak_site", "kind", "title"].every((k) => typeof o[k] === "string") ? (o as PreviewLeak) : null;
};

export type SlideLeak = { key: string; leakId: string; site: string; title: string; kind: LeakKind; thumb: boolean; at: string | null };

const t = (iso: string | null | undefined) => parseUtc(iso ?? undefined)?.getTime() ?? 0;

function goneAt(l: Leak): string | null {
  const gone = (l.events ?? []).filter((e) => e.type === "status" && e.data?.to === "gone").sort((a, b) => t(b.at) - t(a.at))[0];
  return gone?.at ?? l.last_up_at;
}

const PILL_RANK: Record<LeakPill, number> = { live: 0, not_checked: 0, cached: 1, listed: 1, gone: 2 };

export function pickSliderLeaks(leaks: Leak[], preferId: string | null, max = 2): SlideLeak[] {
  return leaks
    .filter((l) => l.preview != null)
    .sort((a, b) => Number(b.leak_id === preferId) - Number(a.leak_id === preferId)
      || PILL_RANK[a.pill] - PILL_RANK[b.pill]
      || t(b.preview?.seen_at) - t(a.preview?.seen_at) || t(b.first_seen_at) - t(a.first_seen_at))
    .slice(0, max)
    .map((l) => ({ key: l.leak_id, leakId: l.leak_id, site: l.leak_site, title: l.title || l.url, kind: leakKind(l), thumb: true, at: null }));
}

export function goneTiles(leaks: Leak[], max = GONE_MAX): SlideLeak[] {
  return leaks
    .filter((l) => l.pill === "gone")
    .map((l) => ({ key: l.leak_id, leakId: l.leak_id, site: l.leak_site, title: l.title || l.url, kind: leakKind(l), thumb: l.preview != null, at: goneAt(l) }))
    .sort((a, b) => t(b.at) - t(a.at))
    .slice(0, max);
}

export const showGone = (removal: Removal | null | undefined, stale: boolean): boolean =>
  !!removal && (removal.view === "track" || removal.view === "past") && !removal.stale && !stale
    && (removal.counts?.gone_after_notice ?? 0) > 0;
