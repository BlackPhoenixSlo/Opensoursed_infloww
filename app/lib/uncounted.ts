import type { PerModelRow, UncountedEntry } from "@/hooks/useStats";
import { fmtPrice } from "@/lib/format";

type Entries = readonly (UncountedEntry | undefined)[];

export const nothingCounted = (entries: Entries, cents: number): boolean =>
  cents === 0 && entries.some((e) => e && (e.state === "not_read_yet" || e.unchecked || (e.events ?? 0) > 0));

const sales = (n: number) => (n === 1 ? "sale" : "sales");
const add = (ns: (number | undefined)[]) => ns.reduce<number>((a, n) => a + (n ?? 0), 0);
const upTo = (word: string, cents: number) => (cents > 0 ? [`too ${word} by up to ${fmtPrice(cents, true)}`] : []);

export function uncountedText(entries: Entries, none: boolean): { line: string | null; mark: string } {
  const seen = add(entries.map((e) => e?.events ?? 0));
  const groups = new Map<string, { type: string; events: number; cents: number | null }>();
  for (const r of entries.flatMap((e) => e?.receipts ?? [])) {
    const key = `${r.type} ${r.cents === null} ${(r.cents ?? 0) < 0}`;
    const g = groups.get(key);
    groups.set(key, g ? { ...g, events: g.events + r.events, cents: r.cents === null ? null : g.cents! + r.cents } : r);
  }
  const receipts = add([...groups.values()].map((g) => g.events));
  const plain = seen - receipts;
  const off = entries.map((e) => e?.booked_off);
  const [changed, high, low] = [add(off.map((o) => o?.events)), add(off.map((o) => o?.high_cents)), add(off.map((o) => o?.low_cents))];
  const more = none ? "" : "more ";
  const named = [...groups.values()].map((g) => `${g.events > 1 ? `${g.events} ` : ""}${g.type} ${
    g.cents === null ? "(amount not known)" : fmtPrice(g.cents, true)}`);
  const unchecked = entries.some((e) => e?.unchecked);
  const counted = seen + changed > 0;
  const gap = high + low > 0;
  const lines = [
    plain > 0 && `${plain} ${more}recent ${sales(plain)} seen, amount not known yet`,
    receipts > 0 && `${receipts} ${more}${receipts === 1 ? "receipt" : "receipts"} not counted: ${named.join(", ")}`,
    changed > 0 && (gap
      ? `${changed} counted ${sales(changed)} changed or gone on the site, earnings may be ${
        [...upTo("high", high), ...upTo("low", low)].join(" or ")}`
      : `${changed} counted ${sales(changed)} changed on the site, total unaffected`),
    unchecked && (counted ? "some sales not checked yet" : "Some sales not checked yet"),
  ].filter(Boolean);
  return {
    line: lines.join("; ") || (none ? "Recent sales not checked yet" : null),
    mark: [seen > 0 && `+${seen} not counted`, high > 0 && "may be too high", low > 0 && "may be too low",
      changed > 0 && !gap && "changed, total unaffected", unchecked && "not checked yet"].filter(Boolean).join(", "),
  };
}

export const hasUncounted = (entries: Entries): boolean => uncountedText(entries, false).line !== null;

export const rangeEndsNow = (toIso: string | null, now = Date.now()): boolean => !toIso || Date.parse(toIso) >= now;
export const uncountedIn = (e: UncountedEntry | undefined, toIso: string | null): UncountedEntry | undefined =>
  (e && (e.state !== "not_read_yet" || e.unchecked || rangeEndsNow(toIso)) ? e : undefined);
export const withUncountedIn = (rows: PerModelRow[], toIso: string | null): PerModelRow[] =>
  rows.map((m) => (m.uncounted ? { ...m, uncounted: uncountedIn(m.uncounted, toIso) } : m));
