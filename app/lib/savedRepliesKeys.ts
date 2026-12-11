import type { QueryClient, QueryKey } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import { relay } from "@/lib/relay";

export const SAVED_REPLIES_KEY = "saved-replies";

export const fanSentKey = (accountId: string | null, fanId: FanId | null): QueryKey =>
  [SAVED_REPLIES_KEY, accountId, "fan-sent", fanId == null ? null : String(fanId)];

export function refreshFanSent(qc: QueryClient, accountId: string, fanId: FanId) {
  const filters = { queryKey: fanSentKey(accountId, fanId), exact: true };
  return qc.cancelQueries(filters).then(() => qc.invalidateQueries(filters));
}

export function markScriptSent(id: number, accountId: string | null): Promise<unknown> {
  return relay.post("/admin/saved-replies/sent", { id }, { cellAccountId: accountId }).catch(() => undefined);
}
