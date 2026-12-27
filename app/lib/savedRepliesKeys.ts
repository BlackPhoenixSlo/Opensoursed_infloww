import type { QueryClient, QueryFilters, QueryKey } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import { relay } from "@/lib/relay";

export const SAVED_REPLIES_KEY = "saved-replies";

export const OVERVIEW_KEY = [SAVED_REPLIES_KEY, "overview"] as const;

// TanStack joins an in-flight read that has no data yet instead of refetching, so cancel first.
const supersede = (qc: QueryClient, filters: QueryFilters) =>
  qc.cancelQueries(filters).then(() => qc.invalidateQueries(filters));

export function refreshScripts(qc: QueryClient, scope: QueryKey) {
  void supersede(qc, { queryKey: OVERVIEW_KEY, exact: true });
  const isStats = ({ queryKey }: { queryKey: QueryKey }) => queryKey.length === 3 && queryKey[2] === "stats";
  void supersede(qc, { queryKey: scope, predicate: isStats });
  return supersede(qc, {
    queryKey: scope,
    predicate: (query) => query.queryKey[1] !== OVERVIEW_KEY[1] && !isStats(query),
  });
}

export const fanSentKey = (accountId: string | null, fanId: FanId | null): QueryKey =>
  [SAVED_REPLIES_KEY, accountId, "fan-sent", fanId == null ? null : String(fanId)];

export function refreshFanSent(qc: QueryClient, accountId: string, fanId: FanId) {
  return supersede(qc, { queryKey: fanSentKey(accountId, fanId), exact: true });
}

export function markScriptSent(id: number, accountId: string | null): Promise<unknown> {
  return relay.post("/admin/saved-replies/sent", { id }, { cellAccountId: accountId }).catch(() => undefined);
}
