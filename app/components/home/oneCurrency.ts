import { codeOf, mergeSubtotals, type Subtotal } from "@/lib/format";

type Priced = {
  currency?: string | null;
  subtotals?: (Subtotal & { net_cents?: number })[];
  rows: readonly { total_cents: number; net_cents?: number }[];
};
type Read<T extends Priced = Priced> = { data?: T };

const rowsIn = (d: Priced) => (Array.isArray(d.rows) ? d.rows : []);
const priced = (d: Priced) =>
  rowsIn(d).some((r) => r.total_cents !== 0 || (r.net_cents ?? 0) !== 0) || !!d.subtotals?.some((s) => s.cents !== 0);

function codeOfReads(qs: readonly Read[]): string | null | undefined {
  const codes = new Set(qs.flatMap((q) => (q.data && priced(q.data) ? [codeOf(q.data)] : [])));
  return codes.size === 0 ? undefined : codes.size === 1 ? [...codes][0] : null;
}

export interface OneCurrency {
  cur: string;
  growth: boolean;
  reads: <T extends Priced>(qs: readonly Read<T>[]) => Read<T>[];
  others: (qs: readonly Read[], net: boolean, sign?: 1 | -1) => Subtotal[];
}

export function oneCurrency(now: readonly Read[], prior: readonly Read[], fallback: string): OneCurrency {
  const all = codeOfReads([...now, ...prior]);
  const cur = all === undefined ? fallback : all ?? "USD";
  const keeps = (d: Priced) => codeOf(d) === cur || (codeOf(d) === null && cur === "USD");
  const amount = (net: boolean) => (s: { cents: number; net_cents?: number }) => (net ? s.net_cents ?? s.cents : s.cents);
  return {
    cur,
    growth: [codeOfReads(now), codeOfReads(prior)].every((c) => c === undefined || (c ?? "USD") === cur),
    reads: (qs) => qs.map((q) => ({ data: q.data && !keeps(q.data) ? { ...q.data, rows: [] } : q.data })),
    others: (qs, net, sign = 1) => mergeSubtotals(qs.map(({ data: d }) => {
      if (!d) return [];
      const subs = d.subtotals?.map((s) => ({ currency: s.currency, cents: sign * amount(net)(s) }));
      if (keeps(d)) return subs ?? [];
      return subs ?? [{ currency: codeOf(d)!, cents: sign * rowsIn(d).reduce((a, r) => a + (net ? r.net_cents ?? 0 : r.total_cents), 0) }];
    })).filter((s) => s.currency !== cur && s.cents !== 0),
  };
}
