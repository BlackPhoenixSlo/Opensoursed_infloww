import type { PerModelRow, UncountedEntry } from "@/hooks/useStats";

type Entries = readonly (UncountedEntry | undefined)[];

export const nothingCounted = (entries: Entries, cents: number): boolean =>
  cents === 0 && entries.some((e) => e && (e.state === "not_read_yet" || (e.events ?? 0) > 0));

export const rangeEndsNow = (toIso: string | null, now = Date.now()): boolean => !toIso || Date.parse(toIso) >= now;
export const uncountedIn = (e: UncountedEntry | undefined, toIso: string | null): UncountedEntry | undefined =>
  (e && (e.state !== "not_read_yet" || rangeEndsNow(toIso)) ? e : undefined);
export const withUncountedIn = (rows: PerModelRow[], toIso: string | null): PerModelRow[] =>
  rows.map((m) => (m.uncounted ? { ...m, uncounted: uncountedIn(m.uncounted, toIso) } : m));
