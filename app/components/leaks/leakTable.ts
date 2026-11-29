import { dayLabel, dayOffset, isNewToday, NOT_CHECKED, pillTotal, when, type Leak, type LeakCounts, type LeakPage, type LeakPill } from "./leakView";

export type LeakKind = "Image set" | "Video" | "Folder" | "Channel" | "Page";

export function leakKind(leak: Pick<Leak, "kind" | "preview">): LeakKind {
  if (leak.kind === "mega") return "Folder";
  if (leak.kind === "telegram") return "Channel";
  if (leak.preview?.vertical === "videos") return "Video";
  if (leak.preview?.vertical === "images" || leak.kind === "media") return "Image set";
  return "Page";
}

export type LeakFilter = "all" | LeakPill | "came_back" | "new_today";

const FILTERS: [LeakFilter, string][] = [
  ["all", "All"], ["live", "Live"], ["cached", "Cached"], ["came_back", "Came back"], ["new_today", "New today"],
  ["listed", "Listed"], ["not_checked", NOT_CHECKED], ["gone", "Gone"],
];

export function filterCount(filter: LeakFilter, c: LeakCounts): number {
  switch (filter) {
    case "all": return pillTotal(c);
    case "came_back": return c.came_back_30d;
    case "new_today": return c.new_today;
    default: return c[filter];
  }
}

export const foundCount = (counts: LeakCounts | null, loaded: number, more: boolean): string =>
  counts ? String(filterCount("all", counts)) : `${loaded}${more ? "+" : ""}`;

export type Chip = { filter: LeakFilter; label: string; count: number | null };

export function chips(counts: LeakCounts | null, active: LeakFilter): Chip[] {
  return FILTERS.flatMap(([filter, label]) => {
    const count = counts ? filterCount(filter, counts) : null;
    const hidden = filter !== "all" && filter !== active && (counts ? count === 0 : filter === "not_checked");
    return hidden ? [] : [{ filter, label, count }];
  });
}

export function matches(leak: Leak, filter: LeakFilter, now: Date, tz: string): boolean {
  if (filter === "all") return true;
  if (filter === "came_back") return leak.came_back;
  if (filter === "new_today") return isNewToday(leak, now, tz);
  return leak.pill === filter;
}

export const loadedLeaks = (pages: LeakPage[] | undefined): Leak[] | null =>
  (pages?.length && pages[0].leaks !== null ? pages.flatMap((p) => p.leaks ?? []) : null);

export function listCounts(counts: LeakCounts | null, leaks: Leak[] | null, hasNext: boolean, now: Date, tz: string): LeakCounts | null {
  if (!counts || !leaks) return counts;
  const n = (f: LeakFilter) => leaks.filter((l) => matches(l, f, now, tz)).length;
  if (hasNext) return { ...counts, new_today: n("new_today") };
  return {
    live: n("live"), cached: n("cached"), gone: n("gone"), listed: n("listed"), not_checked: n("not_checked"),
    new_today: n("new_today"), came_back_30d: n("came_back"), found_on_first_scan: leaks.filter((l) => l.found_on_first_scan).length,
  };
}

export type ListView = { filter: LeakFilter; all: boolean };
export type ListAction = { type: "filter"; filter: LeakFilter } | { type: "showAll" };
export const INITIAL_VIEW: ListView = { filter: "all", all: false };

export function listView(state: ListView, action: ListAction): ListView {
  switch (action.type) {
    case "filter": return state.filter === action.filter ? state : { ...state, filter: action.filter };
    case "showAll": return state.all ? state : { ...state, all: true };
  }
}

export const LIMIT = 10;
export const PHONE_LIMIT = 6;

export type Footer = { shown: number; of: number | null; more: boolean; showAll: boolean; autoLoad: boolean };

export function footer({ loaded, total, all, hasNext, limit = LIMIT }: {
  loaded: number; total: number | null; all: boolean; hasNext: boolean; limit?: number;
}): Footer {
  const shown = all ? loaded : Math.min(loaded, limit);
  const of = hasNext ? (total === null ? null : Math.max(total, loaded)) : loaded;
  const more = of === null || shown < of;
  return { shown, of, more, showAll: !all && more, autoLoad: all && hasNext && (of === null || loaded < of) };
}

export function siteParts(url: string, fallback: string): { host: string; path: string } {
  try {
    const u = new URL(url);
    const path = `${u.pathname}${u.search}`.replace(/\/$/, "");
    return { host: u.hostname.replace(/^www\./, ""), path };
  } catch {
    return { host: fallback, path: "" };
  }
}

export function firstSeen(iso: string, now: Date, tz: string): string {
  const diff = dayOffset(iso, now, tz);
  if (diff === 0) return "Today";
  if (diff === -1) return "Yesterday";
  return dayLabel(iso, now, tz) ?? iso;
}

export function lastChecked(leak: Pick<Leak, "pill" | "last_probe_at">, now: Date, tz: string): { text: string; probed: boolean } {
  if (leak.pill === "listed") return { text: "Not probed", probed: false };
  if (leak.pill === "not_checked") return { text: "Not yet", probed: false };
  const at = leak.last_probe_at && when(leak.last_probe_at, now, tz);
  return at ? { text: at.replace(/^Today /, ""), probed: true } : { text: "Not yet", probed: false };
}
