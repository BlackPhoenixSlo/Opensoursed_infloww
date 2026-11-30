import type { GoogleTab } from "./leakGoogle";
import { leakKind } from "./leakTable";
import { firstSeen, seenNote, type Leak } from "./leakView";

export function seedQuery(identity: { username?: string | null } | null | undefined, name: string): string {
  const who = identity?.username?.trim() || name.trim();
  return who ? `${who} nude` : "";
}

const TAB_PARAM: Record<GoogleTab, string> = { all: "", images: "&tbm=isch", videos: "&tbm=vid" };

export const searchUrl = (query: string, tab: GoogleTab) =>
  `https://www.google.com/search?safe=off${TAB_PARAM[tab]}&q=${encodeURIComponent(query.trim())}`;

export function crumbs(url: string): string {
  try {
    const u = new URL(url);
    const segs = u.pathname.split("/").filter(Boolean).slice(0, 3).map((s) => {
      try { return decodeURIComponent(s); } catch { return s; }
    });
    return `${u.protocol}//${u.hostname}${segs.length ? ` › ${segs.join(" › ")}` : ""}`;
  } catch {
    return url;
  }
}

export function siteName(site: string): string {
  const base = site.replace(/^www\./i, "").split(".")[0] || site;
  return base.charAt(0).toUpperCase() + base.slice(1);
}

export const isVideoLeak = (l: Pick<Leak, "preview" | "page_kind">): boolean =>
  l.preview?.vertical === "videos" || l.page_kind === "video";

export const serpRows = (leaks: Leak[]): Leak[] => leaks.filter((l) => l.kind !== "media");

export const videoRows = (leaks: Leak[]): Leak[] => leaks.filter(isVideoLeak);

export const rowSnippet = (l: Leak, now: Date, tz: string): string => `${leakKind(l)} · ${seenNote(l, now, tz)}`;

export const videoMeta = (l: Leak, now: Date, tz: string): string => `${siteName(l.leak_site)} · ${firstSeen(l.first_seen_at, now, tz)}`;
