import { beforeToday, isNewToday, mapCounts, NOT_CHECKED, pillTotal, type Count, type ListCounts, type Leak, type LeakCounts, type LeakPage, type LeakPill } from "./leakView";

export type LeakKind = "Image set" | "Video" | "Folder" | "Channel" | "Page";

export const isVideoLeak = (leak: Pick<Leak, "preview" | "page_kind">): boolean =>
  leak.preview?.vertical === "videos" || leak.page_kind === "video";

export function leakKind(leak: Pick<Leak, "kind" | "preview" | "page_kind">): LeakKind {
  if (leak.kind === "mega") return "Folder";
  if (leak.kind === "telegram") return "Channel";
  if (isVideoLeak(leak)) return "Video";
  if (leak.preview?.vertical === "images" || leak.kind === "media") return "Image set";
  return "Page";
}

export type LeakViewMode = "list" | "google" | "mega";

export const viewMode = (raw: string | null): LeakViewMode => (raw === "list" || raw === "mega" ? raw : "google");

export function leakTabs({ previews, megaCount, more, asked }: {
  previews: boolean; megaCount: number; more: boolean; asked: LeakViewMode;
}): { tabs: LeakViewMode[]; view: LeakViewMode } {
  const tabs: LeakViewMode[] = ["list"];
  if (previews) tabs.push("google");
  if (megaCount > 0 || more || asked === "mega") tabs.push("mega");
  return { tabs, view: tabs.includes(asked) ? asked : previews ? "google" : "list" };
}

export const megaLeaks = (leaks: Leak[]): Leak[] => leaks.filter((l) => l.kind === "mega");

export type LeakFilter = "all" | LeakPill | "came_back" | "new_today";

const FILTERS: [LeakFilter, string][] = [
  ["all", "All"], ["live", "Live"], ["cached", "Cached"], ["came_back", "Came back"], ["new_today", "New today"],
  ["listed", "Listed"], ["not_checked", NOT_CHECKED], ["gone", "Gone"],
];

export function filterCount(filter: LeakFilter, counts: ListCounts | null): Count | null {
  if (!counts) return null;
  if (filter === "new_today") return counts.newToday;
  const n = filter === "all" ? pillTotal(counts) : counts[filter === "came_back" ? "came_back_30d" : filter];
  return { n, partial: false };
}

export const foundCount = (counts: LeakCounts | null, loaded: number, more: boolean): string =>
  counts ? String(pillTotal(counts)) : `${loaded}${more ? "+" : ""}`;

export type Chip = { filter: LeakFilter; label: string; count: Count | null };

export function chips(counts: ListCounts | null, active: LeakFilter): Chip[] {
  return FILTERS.flatMap(([filter, label]) => {
    const count = filterCount(filter, counts);
    const hidden = filter !== "all" && filter !== active && (counts ? count?.n === 0 && !count.partial : filter === "not_checked");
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

export const STALE_COPY = "Showing the last good copy.";

export function pageStatus(pages: LeakPage[] | undefined, query: {
  isPending: boolean; isError: boolean; isRefetchError: boolean;
}) {
  if (query.isPending) return "pending";
  if (pages?.[0]?.leaks === null || (!pages?.length && query.isError)) return "unavailable";
  if (pages?.some((p) => p.stale) || query.isRefetchError) return "stale";
  return "ready";
}

export const moreOnServer = (pages: LeakPage[] | undefined): boolean => !!pages?.at(-1)?.next_cursor;

export const stoppedCursor = (hasNext: boolean, moreExpected: boolean): boolean => !hasNext && moreExpected;

export function listCounts(counts: LeakCounts | null, leaks: Leak[] | null, hasNext: boolean, now: Date, tz: string): ListCounts | null {
  if (!counts) return null;
  if (!leaks) return { ...counts, newToday: null };
  const tally = (filter: LeakFilter) => leaks.filter((leak) => matches(leak, filter, now, tz)).length;
  const newToday = { n: tally("new_today"), partial: hasNext && !leaks.some((l) => beforeToday(l.first_seen_at, now, tz)) };
  const totals = hasNext ? counts : mapCounts((key) => key === "found_on_first_scan"
    ? leaks.filter((l) => l.found_on_first_scan).length
    : tally(key === "came_back_30d" ? "came_back" : key));
  return { ...totals, newToday };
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

const AUTO_PAGE_LIMIT = 10;

export function footer({ loaded, total, all, hasNext, pageCount = 1, moreExpected = hasNext, fetchError = false, limit = LIMIT }: {
  loaded: number; total: number | null; all: boolean; hasNext: boolean; pageCount?: number; moreExpected?: boolean; fetchError?: boolean; limit?: number;
}) {
  const shown = all ? loaded : Math.min(loaded, limit);
  const of = hasNext ? (total === null || total <= loaded ? null : total) : loaded;
  const more = hasNext || shown < loaded;
  const autoLoad = all && hasNext && pageCount <= AUTO_PAGE_LIMIT && !fetchError;
  return {
    shown, of, more, showAll: !all && more, autoLoad,
    manualLoad: hasNext && (fetchError || (all && !autoLoad)),
    cursorStopped: stoppedCursor(hasNext, moreExpected),
  };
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
