import type { QueryClient, QueryKey } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";

export const SAVED_REPLIES_KEY = "saved-replies";

export const fanSentKey = (accountId: string | null, fanId: FanId | null): QueryKey =>
  [SAVED_REPLIES_KEY, accountId, "fan-sent", fanId == null ? null : String(fanId)];

export function refreshFanSent(qc: QueryClient, accountId: string, fanId: FanId) {
  const filters = { queryKey: fanSentKey(accountId, fanId), exact: true };
  return qc.cancelQueries(filters).then(() => qc.invalidateQueries(filters));
}
