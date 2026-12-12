import type { Query, QueryClient, QueryFilters } from "@tanstack/react-query";

const marks = new WeakMap<Query, Promise<unknown>>();
let claiming: ReadonlySet<Query> | null = null;

export function resyncInvalidate(qc: QueryClient, filters: QueryFilters, invalidate: () => Promise<unknown>): void {
  const active = qc.getQueryCache().findAll({ ...filters, type: "active" });
  const before = active.map((q) => q.promise);
  claiming = new Set(active);
  try {
    void invalidate();
  } finally {
    claiming = null;
  }
  active.forEach((q, i) => { if (q.promise && q.promise !== before[i]) marks.set(q, q.promise); });
}

export function inResyncRefetch(): boolean {
  return claiming !== null;
}

export function resyncPending(q: Query | undefined): boolean {
  if (!q) return false;
  if (claiming?.has(q)) return true;
  return !!q.promise && marks.get(q) === q.promise;
}
