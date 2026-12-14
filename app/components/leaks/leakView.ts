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

export const COUNT_KEYS = ["live", "cached", "gone", "listed", "not_checked", "found_on_first_scan", "came_back_30d"] as const;
export type LeakCounts = Record<typeof COUNT_KEYS[number], number>;
export type Count = { n: number; partial: boolean };
export type ListCounts = LeakCounts & { newToday: Count | null };

export function mapCounts(count: (key: typeof COUNT_KEYS[number]) => number): LeakCounts {
  return Object.fromEntries(COUNT_KEYS.map((key) => [key, count(key)])) as LeakCounts;
}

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
  page_kind?: "video" | "image" | "post" | "unknown" | "numbered" | "search" | "profile" | "listing" | null;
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

export type LeakPreview = { vertical: "images" | "videos" | "site"; seen_at: string };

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

function relativeDay(iso: string, now: Date, tz: string) {
  const a = at(iso, now, tz);
  if (!a) return null;
  const word = a.diff === 0 ? "Today" : a.diff === -1 ? "Yesterday" : a.diff === 1 ? "Tomorrow" : null;
  const date = dated(a.t, a.n);
  const pastWord = a.diff <= 0 ? word : null;
  return { ...a, word, pastLabel: pastWord ?? date, pastLabelInSentence: pastWord?.toLowerCase() ?? date, time: a.t.time };
}

export function when(iso: string, now: Date, tz: string): string | null {
  const day = relativeDay(iso, now, tz);
  return day && `${day.pastLabel} ${day.time}`;
}

export function firstSeen(iso: string, now: Date, tz: string): string {
  return relativeDay(iso, now, tz)?.pastLabel ?? iso;
}

function probeTime(iso: string, now: Date, tz: string): string | null {
  const day = relativeDay(iso, now, tz);
  return day && (day.diff === 0 ? day.time : `${day.pastLabel} ${day.time}`);
}

export function lastChecked(leak: Pick<Leak, "pill" | "last_probe_at">, now: Date, tz: string): { text: string; probed: boolean } {
  if (leak.pill === "listed") return { text: "Not probed", probed: false };
  const text = leak.pill !== "not_checked" && leak.last_probe_at && probeTime(leak.last_probe_at, now, tz);
  return text ? { text, probed: true } : { text: "Not yet", probed: false };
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
    const back = c.came_back_30d > 0;
    const label = [c.live > 0 && `${c.live} up now`, back && "came back"].filter(Boolean).join(", ");
    if (!label) continue;
    out[r.account_id] = back ? { count: c.live, label, dot: "pink" } : { count: c.live, label };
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

export const beforeToday = (iso: string, now: Date, tz: string): boolean => {
  const day = relativeDay(iso, now, tz);
  return day !== null && day.diff < 0;
};

export const isNewToday = (leak: Pick<Leak, "found_on_first_scan" | "kind" | "first_seen_at">, now: Date, tz: string): boolean =>
  !leak.found_on_first_scan && leak.kind !== "media" && relativeDay(leak.first_seen_at, now, tz)?.diff === 0;

export function seenNote(leak: Leak, now: Date, tz: string): string {
  const day = dayLabel(leak.first_seen_at, now, tz) ?? leak.first_seen_at;
  if (leak.found_on_first_scan) return `Found on first scan · ${day}`;
  return isNewToday(leak, now, tz) ? "New today" : `First seen ${day}`;
}

export function checkedAt(iso: string | null, now: Date, tz: string): string | null {
  const day = iso && relativeDay(iso, now, tz);
  return day ? `Checked ${day.pastLabelInSentence} ${day.time}` : null;
}

export function checkedLine(row: Pick<LeakRosterRow, "reachable" | "last_checked_at" | "next_check_at">, now: Date, tz: string): string {
  if (!row.reachable) return NOT_REACHABLE;
  return checkedAt(row.last_checked_at, now, tz) || (row.next_check_at && nextCheck(row.next_check_at, now, tz)) || NOT_CHECKED;
}

function weekday(iso: string, now: Date, tz: string): string | null {
  const day = relativeDay(iso, now, tz);
  if (!day) return null;
  if (day.diff >= 0 && day.word) return day.word.toLowerCase();
  if (day.diff > 1 && day.diff < 7) return new Intl.DateTimeFormat("en-GB", { timeZone: tz, weekday: "short" }).format(parseUtc(iso)!);
  return dated(day.t, day.n);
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
  const checked = last && probeTime(last, now, tz);
  if (checked) bits.push(`Last checked ${checked}`);
  const next = pickIso(rows.map((r) => r.next_check_at), false);
  const day = next && weekday(next, now, tz);
  if (day) bits.push(`Next full search ${day}`);
  return bits.length ? bits.join(" · ") : null;
}

export type StripCell = { key: "new" | "back" | "gone" | "up"; label: string; value: number | string; sub: string | null };

export const pillTotal = (c: Pick<LeakCounts, LeakPill>): number => c.live + c.cached + c.gone + c.listed + c.not_checked;

export const seededCounts = (row: Pick<LeakRosterRow, "seeded" | "counts"> | null | undefined): LeakCounts | null =>
  (row?.seeded && row.counts) || null;

export function totalCounts(all: (LeakCounts | null)[]): LeakCounts | null {
  const known = all.filter((c): c is LeakCounts => !!c);
  if (!known.length) return null;
  return mapCounts((key) => known.reduce((n, c) => n + c[key], 0));
}

export type WeekSums = { new: number; gone: number };

export const weekSums = (rows: Pick<LeakRosterRow, "seeded" | "counts" | "this_week">[]): WeekSums =>
  rows.reduce((w, r) => (seededCounts(r) ? { new: w.new + (r.this_week?.new ?? 0), gone: w.gone + (r.this_week?.gone ?? 0) } : w), { new: 0, gone: 0 });

export function stripCells(c: ListCounts | null, week: WeekSums, scope: "creator" | "all"): StripCell[] | null {
  if (!c) return null;
  const today = c.newToday;
  const todayValue = today === null ? "—" : today.partial ? `${today.n}+` : today.n;
  const firstScan = scope === "creator" && c.found_on_first_scan > 0 && c.found_on_first_scan === pillTotal(c) && week.new === 0;
  return [
    firstScan ? { key: "new", label: "Found on first scan", value: c.found_on_first_scan, sub: null }
      : { key: "new", label: "New today", value: todayValue, sub: today?.partial ? "Loaded so far" : null },
    { key: "back", label: "Came back", value: c.came_back_30d, sub: "In the last 30 days" },
    { key: "gone", label: "Gone this week", value: week.gone, sub: `${c.gone} gone in total` },
    { key: "up", label: "Up now", value: c.live + c.cached, sub: c.cached ? `${c.cached} only in Google's cache` : null },
  ];
}
