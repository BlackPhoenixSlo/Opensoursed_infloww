"use client";


import { type FanId } from "@/lib/fanId";
import { patchChatCaches, patchFanRows } from "@/lib/chatsCache";
import { useToggleMessageFlag, type MessageFlagSpec } from "@/hooks/useToggleMessageFlag";

const PIN: MessageFlagSpec = {
  field: "isPinned",
  label: "pin",
  path: (id, fanId) => `/api/of/v2/messages/${id}/pin/user/${fanId}`,
  // The rail reads chat-pinned from OF, which knows nothing of the optimistic click and would win over it.
  invalidates: (accountId, fanId) => ["chat-pinned", accountId, String(fanId)],
  onSuccess: (qc, accountId, fanId, next) => {
    patchChatCaches(qc, accountId, (data) =>
      patchFanRows(data, accountId, fanId, (row) => ({
        countPinnedMessages: Math.max(0, (row.countPinnedMessages ?? 0) + (next ? 1 : -1)),
      })),
    );
  },
};

export function useTogglePinMessage(accountId: string | null, fanId: FanId | null) {
  return useToggleMessageFlag(accountId, fanId, PIN);
}
