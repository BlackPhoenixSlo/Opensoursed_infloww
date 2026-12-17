import { type StatCol, STAT_COLS } from "./reportsMath";

const INDEX = new Map(STAT_COLS.map((c, i) => [c.key, i]));
const BY_KEY = new Map(STAT_COLS.map((c) => [c.key, c]));

export const DEFAULT_KEYS: readonly string[] = STAT_COLS.filter((c) => c.show).map((c) => c.key);

export const offOk = (aeOn: boolean) => (k: string) => aeOn || !BY_KEY.get(k)?.aeOnly;

export function shownKeys(stored: readonly string[] | null | undefined, aeOn = false): string[] {
  const keys = Array.isArray(stored) ? [...new Set(stored)].filter((k) => INDEX.has(k)) : [...DEFAULT_KEYS];
  return keys.filter(offOk(aeOn));
}

export function toggleCol(keys: readonly string[], key: string): string[] {
  if (keys.includes(key)) return keys.filter((k) => k !== key);
  const at = INDEX.get(key);
  if (at === undefined) return [...keys];
  const before = keys.findIndex((k) => (INDEX.get(k) ?? -1) > at);
  return before < 0 ? [...keys, key] : [...keys.slice(0, before), key, ...keys.slice(before)];
}

export function moveCol(keys: readonly string[], key: string, dir: -1 | 1): string[] {
  const i = keys.indexOf(key);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= keys.length) return [...keys];
  const next = [...keys];
  [next[i], next[j]] = [next[j], next[i]];
  return next;
}

export function colsOf(keys: readonly string[]): StatCol[] {
  return keys.flatMap((k) => BY_KEY.get(k) ?? []);
}

export function hiddenCols(keys: readonly string[], aeOn = false): StatCol[] {
  const shown = new Set(keys);
  return STAT_COLS.filter((c) => !shown.has(c.key) && (aeOn || !c.aeOnly));
}
