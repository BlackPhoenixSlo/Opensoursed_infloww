import type { FanId } from "@/lib/fanId";
import { relay } from "@/lib/relay";

import { buildAddPayload, type NameWrite } from "./listWritesForm";

const seg = (id: FanId) => encodeURIComponent(String(id));

export function fanvueListWrites(accountId: string) {
  const ctx = { accountId };
  return {
    name: (w: NameWrite) => (w.kind === "create"
      ? relay.post("/api/of/v2/lists", { name: w.name }, ctx)
      : relay.patch(`/api/of/v2/lists/${seg(w.id)}`, { name: w.name }, ctx)),
    remove: (id: FanId) => relay.delete(`/api/of/v2/lists/${seg(id)}`, ctx),
    addUsers: (listId: string, picked: readonly FanId[]) =>
      relay.post<Record<string, FanId[]> | null>("/api/of/v2/lists/users", buildAddPayload(listId, picked), ctx),
    removeUser: (listId: FanId, fanId: FanId) => relay.delete(`/api/of/v2/lists/${seg(listId)}/users/${seg(fanId)}`, ctx),
  };
}
