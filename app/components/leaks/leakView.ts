import type { CreatorBadge } from "@/components/shell/CreatorRail";
import { parseUtc } from "@/lib/format";

import type { IdentityStart } from "./IdentityForm";
import type { LeakLane, LeakWeek } from "./leakCoverage";
import type { Removal, RemovalOffer, RemovalStatus } from "./removalOffer";

export const NOT_TRACKED = "Not tracked";
export const NOT_CHECKED = "Not checked yet";
export const NOT_REACHABLE = "Not reachable";
export const TRACKING_ON = "Tracking on";
export const PAUSED = "Paused";

export type LeakCounts = {
  live: number;
  cached: number;
  gone: number;
  listed: number;
  not_checked: number;
  new_today: number;
  found_on_first_scan: number;
  came_back_30d: number;
};

export type LeakRosterRow = {
  account_id: string;
  name: string;
  platform: string;
  username: string;
  display_name: string;
  on: boolean;
  synced: boolean;
  reachable: boolean;
  seeded: boolean;
  paused: boolean;
  paused_since: string | null;
  last_checked_at: string | null;
  next_check_at: string | null;
  counts: LeakCounts | null;
  this_week: LeakWeek | null;
  service_status: RemovalStatus | null;
};

export type LeakPill = "live" | "cached" | "gone" | "listed" | "not_checked";

export type Leak = {
  leak_id: string;
  url: string;
  leak_site: string;
  kind: string;
  sources: string[];
  title: string;
  pill: LeakPill;
  came_back: boolean;
  found_on_first_scan: boolean;
  first_seen_at: string;
  last_up_at: string | null;
  last_probe_at: string | null;
  origin_status: string | null;
  account_id?: string;
  preview: LeakPreview | null;
  events?: LeakEvent[];
};

export type LeakEvent = { at: string; type: string; data?: { to?: string } | null };

export type LeakPreview = { vertical: "images" | "videos"; seen_at: string };

export type LeakPage = { leaks: Leak[] | null; next_cursor: string | null; stale: boolean };

export type LeakRemovalPage = LeakPage & { removal: Removal | null; offer: RemovalOffer | null };

export type LeakWatchRead = LeakRemovalPage & {
  tracked: boolean;
  identity: (IdentityStart & { platform: string; on: boolean }) | null;
  suggested: IdentityStart | null;
  synced: boolean;
  lanes: LeakLane[] | null;
  this_week: LeakWeek | null;
  next_refresh_at: string | null;
  last_checked_at: string | null;
};

export type LeakRoster = {
  rows: LeakRosterRow[];
  untracked: { account_id: string; name: string }[];
  stale: boolean;
  fetched_at: string | null;
};

type Local = { day: number; year: number; date: string; hour: number; time: string };

function local(d: Date, tz: string): Local {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-GB", {
    timeZone: tz, year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(d).map((p) => [p.type, p.value]));
  const ymd = new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
  const [y, m, dd] = ymd.split("-").map(Number);
  return {
    day: Date.UTC(y, m - 1, dd) / 86_400_000,
    year: y,
    date: `${parts.day} ${parts.month}`,
    hour: Number(parts.hour),
    time: `${parts.hour}:${parts.minute}`,
  };
}

function at(iso: string, now: Date, tz: string): { t: Local; n: Local; diff: number } | null {
  const d = parseUtc(iso);
  if (!d) return null;
  const t = local(d, tz);
  const n = local(now, tz);
  return { t, n, diff: t.day - n.day };
}

const dated = (t: Local, n: Local) => (t.year === n.year ? t.date : `${t.date} ${t.year}`);

export function dayLabel(iso: string, now: Date, tz: string): string | null {
  const a = at(iso, now, tz);
  return a && dated(a.t, a.n);
}

export function when(iso: string, now: Date, tz: string): string | null {
  const a = at(iso, now, tz);
  if (!a) return null;
  const { t, n, diff } = a;
  if (diff === 0) return `Today ${t.time}`;
  if (diff === -1) return `Yesterday ${t.time}`;
  return `${dated(t, n)} ${t.time}`;
}

export function nextCheck(iso: string, now: Date, tz: string): string | null {
  const a = at(iso, now, tz);
  if (!a) return null;
  const { t, n, diff } = a;
  if ((diff === 0 && t.hour >= 18) || (diff === 1 && t.hour < 12)) return "Next check tonight";
  if (diff === 0) return `Next check today ${t.time}`;
  if (diff === 1) return `Next check tomorrow ${t.time}`;
  return `Next check ${dated(t, n)} ${t.time}`;
}

export function pausedLabel(row: Pick<LeakRosterRow, "on" | "paused" | "paused_since">, now: Date, tz: string): string | null {
  if (row.on && !row.paused) return null;
  const since = row.paused_since && dayLabel(row.paused_since, now, tz);
  return since ? `Paused since ${since}` : PAUSED;
}

export function entryNote(row: LeakRosterRow, now: Date, tz: string): string {
  if (!row.reachable) return NOT_REACHABLE;
  const paused = pausedLabel(row, now, tz);
  if (paused) return paused;
  const c = seededCounts(row);
  if (!c) return NOT_CHECKED;
  const total = pillTotal(c);
  const fresh = row.this_week?.new ?? 0;
  if (fresh === 0 && c.found_on_first_scan === total) return `Found on first scan · ${c.found_on_first_scan}`;
  return fresh ? `${c.live} up now · ${fresh} new this week` : `${c.live} up now`;
}

export function rosterNotes(roster: LeakRoster, now: Date, tz: string): Record<string, string> {
  const notes: Record<string, string> = {};
  for (const r of roster.rows) {
    const note = entryNote(r, now, tz);
    const checked = roster.stale && r.reachable && r.last_checked_at ? when(r.last_checked_at, now, tz) : null;
    notes[r.account_id] = checked ? `${note} · last checked ${checked}` : note;
  }
  for (const u of roster.untracked) notes[u.account_id] = NOT_TRACKED;
  return notes;
}

export function rosterBadges(rows: LeakRosterRow[]): Record<string, CreatorBadge> {
  const out: Record<string, CreatorBadge> = {};
  for (const r of rows) {
    const c = r.reachable ? seededCounts(r) : null;
    if (!c) continue;
    const mark = c.came_back_30d > 0 ? { word: "came back", dot: "pink" as const } : c.new_today > 0 ? { word: "new today", dot: "info" as const } : null;
    const label = [c.live > 0 && `${c.live} up now`, mark?.word].filter(Boolean).join(", ");
    if (!label) continue;
    out[r.account_id] = mark ? { count: c.live, label, dot: mark.dot } : { count: c.live, label };
  }
  return out;
}

export function untrack(roster: LeakRoster, accountId: string): LeakRoster {
  const gone = roster.rows.find((r) => r.account_id === accountId);
  if (!gone) return roster;
  return {
    ...roster,
    rows: roster.rows.filter((r) => r !== gone),
    untracked: [...roster.untracked, { account_id: accountId, name: gone.name }],
  };
}

export const withoutCreator = (page: LeakPage, accountId: string): LeakPage =>
  page.leaks ? { ...page, leaks: page.leaks.filter((l) => l.account_id !== accountId) } : page;

export const withSnooze = (page: LeakRemovalPage, snoozedUntil: string): LeakRemovalPage =>
  page.removal && page.offer
    ? { ...page, removal: { ...page.removal, offer_snoozed_until: snoozedUntil }, offer: null }
    : page;

export const viewerZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

export const PILL_LABEL: Record<LeakPill, string> = {
  live: "Live", cached: "Cached", gone: "Gone", listed: "Listed", not_checked: NOT_CHECKED,
};

export const LEGEND: [LeakPill, string][] = [
  ["live", "The page loads and the Leak is up."],
  ["cached", "Gone from the site, but Google still shows it."],
  ["gone", "Gone from the site and not seen in Google."],
  ["listed", "A Mega, Telegram or file-host link: listed, never opened."],
  ["not_checked", "Found, but the daily check has not opened it yet."],
];

export const dayOffset = (iso: string, now: Date, tz: string): number | null => at(iso, now, tz)?.diff ?? null;

export const isNewToday = (leak: Pick<Leak, "found_on_first_scan" | "kind" | "first_seen_at">, now: Date, tz: string): boolean =>
  !leak.found_on_first_scan && leak.kind !== "media" && dayOffset(leak.first_seen_at, now, tz) === 0;

export function seenNote(leak: Leak, now: Date, tz: string): string {
  const day = dayLabel(leak.first_seen_at, now, tz) ?? leak.first_seen_at;
  if (leak.found_on_first_scan) return `Found on first scan · ${day}`;
  return isNewToday(leak, now, tz) ? "New today" : `First seen ${day}`;
}

export function checkedAt(iso: string | null, now: Date, tz: string): string | null {
  const last = iso && when(iso, now, tz);
  return last ? `Checked ${last.charAt(0).toLowerCase()}${last.slice(1)}` : null;
}

export function checkedLine(row: Pick<LeakRosterRow, "reachable" | "last_checked_at" | "next_check_at">, now: Date, tz: string): string {
  if (!row.reachable) return NOT_REACHABLE;
  return checkedAt(row.last_checked_at, now, tz) || (row.next_check_at && nextCheck(row.next_check_at, now, tz)) || NOT_CHECKED;
}

function weekday(iso: string, now: Date, tz: string): string | null {
  const a = at(iso, now, tz);
  if (!a) return null;
  if (a.diff === 0) return "today";
  if (a.diff === 1) return "tomorrow";
  if (a.diff > 1 && a.diff < 7) return new Intl.DateTimeFormat("en-GB", { timeZone: tz, weekday: "short" }).format(parseUtc(iso)!);
  return dated(a.t, a.n);
}

const pickIso = (values: (string | null)[], latest: boolean): string | null => {
  let best: string | null = null;
  let bestAt = 0;
  for (const v of values) {
    const t = v ? parseUtc(v)?.getTime() : undefined;
    if (t === undefined) continue;
    if (best === null || (latest ? t > bestAt : t < bestAt)) [best, bestAt] = [v, t];
  }
  return best;
};

export function pageMeta(rows: Pick<LeakRosterRow, "last_checked_at" | "next_check_at">[], now: Date, tz: string): string | null {
  const bits: string[] = [];
  const last = pickIso(rows.map((r) => r.last_checked_at), true);
  const a = last && at(last, now, tz);
  if (a) bits.push(`Last checked ${a.diff === 0 ? a.t.time : when(last, now, tz)}`);
  const next = pickIso(rows.map((r) => r.next_check_at), false);
  const day = next && weekday(next, now, tz);
  if (day) bits.push(`Next full search ${day}`);
  return bits.length ? bits.join(" · ") : null;
}

export type StripCell = { key: "new" | "back" | "gone" | "up"; label: string; value: number; sub: string | null };

export const pillTotal = (c: Pick<LeakCounts, LeakPill>): number => c.live + c.cached + c.gone + c.listed + c.not_checked;

export const seededCounts = (row: Pick<LeakRosterRow, "seeded" | "counts"> | null | undefined): LeakCounts | null =>
  (row?.seeded && row.counts) || null;

export function totalCounts(all: (LeakCounts | null)[]): LeakCounts | null {
  const known = all.filter((c): c is LeakCounts => !!c);
  if (!known.length) return null;
  const sum = (k: keyof LeakCounts) => known.reduce((n, c) => n + c[k], 0);
  return {
    live: sum("live"), cached: sum("cached"), gone: sum("gone"), listed: sum("listed"), not_checked: sum("not_checked"),
    new_today: sum("new_today"), found_on_first_scan: sum("found_on_first_scan"), came_back_30d: sum("came_back_30d"),
  };
}

export type WeekSums = { new: number; gone: number };

export const weekSums = (rows: Pick<LeakRosterRow, "seeded" | "counts" | "this_week">[]): WeekSums =>
  rows.reduce((w, r) => (seededCounts(r) ? { new: w.new + (r.this_week?.new ?? 0), gone: w.gone + (r.this_week?.gone ?? 0) } : w), { new: 0, gone: 0 });

export function stripCells(c: LeakCounts | null, week: WeekSums, scope: "creator" | "all"): StripCell[] | null {
  if (!c) return null;
  const firstScan = scope === "creator" && c.found_on_first_scan > 0 && c.found_on_first_scan === pillTotal(c) && week.new === 0;
  return [
    firstScan ? { key: "new", label: "Found on first scan", value: c.found_on_first_scan, sub: null }
      : { key: "new", label: "New today", value: c.new_today, sub: null },
    { key: "back", label: "Came back", value: c.came_back_30d, sub: "In the last 30 days" },
    { key: "gone", label: "Gone this week", value: week.gone, sub: `${c.gone} gone in total` },
    { key: "up", label: "Up now", value: c.live + c.cached, sub: c.cached ? `${c.cached} only in Google's cache` : null },
  ];
}
