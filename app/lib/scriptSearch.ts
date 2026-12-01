export const needleOf = (q: string) => q.trim().toLowerCase();

const WORD_CHAR = /[\p{L}\p{N}]/u;
const TIER = 1e4;
const WEAK = 2 * TIER;

function hitIn(hay: string, needle: string): number {
  let best = -1;
  for (let i = hay.indexOf(needle); i !== -1; i = hay.indexOf(needle, i + 1)) {
    if (i === 0) return hay.length === needle.length ? 0 : 1;
    if (!WORD_CHAR.test(hay[i - 1])) return 2;
    best = 3;
  }
  return best;
}

export function queryRank(fields: readonly string[], needle: string, nameFields = fields.length): number {
  let best = -1;
  for (let f = 0; f < fields.length; f++) {
    const hit = hitIn(fields[f], needle);
    if (hit === -1) continue;
    const tier = f >= nameFields || hit === 3 ? 2 : hit === 0 ? 0 : 1;
    const rank = tier * TIER + f * 4 + hit;
    if (best === -1 || rank < best) best = rank;
  }
  return best;
}

export const isStrong = (rank: number) => rank !== -1 && rank < WEAK;

function hits<T>(items: readonly T[], needle: string, fieldsOf: (t: T) => readonly string[], nameFields?: number) {
  const all = items.map((t, i) => ({ t, i, rank: queryRank(fieldsOf(t), needle, nameFields) })).filter((x) => x.rank !== -1);
  return all.some((x) => isStrong(x.rank)) ? all.filter((x) => isStrong(x.rank)) : all;
}

export function filterByQuery<T>(
  items: readonly T[], q: string, fieldsOf: (t: T) => readonly string[], nameFields?: number,
): readonly T[] {
  const needle = needleOf(q);
  return needle ? hits(items, needle, fieldsOf, nameFields).map((x) => x.t) : items;
}

export function rankByQuery<T>(
  items: readonly T[], q: string, fieldsOf: (t: T) => readonly string[], nameFields?: number,
): readonly T[] {
  const needle = needleOf(q);
  if (!needle) return items;
  return hits(items, needle, fieldsOf, nameFields).sort((a, b) => a.rank - b.rank || a.i - b.i).map((x) => x.t);
}

export function lowerFieldsCache<T extends object>(fields: (t: T) => readonly (string | null | undefined)[]) {
  const cache = new WeakMap<T, readonly string[]>();
  return (t: T): readonly string[] => {
    let v = cache.get(t);
    if (v === undefined) {
      v = fields(t).map((s) => (s ?? "").toLowerCase());
      cache.set(t, v);
    }
    return v;
  };
}
