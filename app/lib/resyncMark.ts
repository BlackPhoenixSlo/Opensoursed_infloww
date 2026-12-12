import type { Query, QueryClient, QueryFilters } from "@tanstack/react-query";

import { invalidateVaultQueries } from "@/lib/vaultInvalidation";

const marks = new WeakMap<Query, Promise<unknown>>();
let claiming: ReadonlySet<Query> | null = null;

export function resyncInvalidate(qc: QueryClient, filters: QueryFilters = {}): void {
  const active = qc.getQueryCache().findAll({ ...filters, type: "active" });
  const busy = new Set(active.filter((q) => q.state.fetchStatus === "fetching" && !resyncPending(q)));
  const idle = active.filter((q) => !busy.has(q));
  const only = (inBusy: boolean) => ({ ...filters, predicate: (q: Query) => busy.has(q) === inBusy && (filters.predicate?.(q) ?? true) });
  const before = idle.map((q) => q.promise);
  claiming = new Set(idle);
  try {
    void invalidateVaultQueries(qc, only(false));
  } finally {
    claiming = null;
  }
  idle.forEach((q, i) => { if (q.promise && q.promise !== before[i]) marks.set(q, q.promise); });
  if (busy.size) void invalidateVaultQueries(qc, only(true));
}

export function inResyncRefetch(): boolean {
  return claiming !== null;
}

export function resyncPending(q: Query | undefined): boolean {
  if (!q) return false;
  if (claiming?.has(q)) return true;
  return !!q.promise && marks.get(q) === q.promise;
}
