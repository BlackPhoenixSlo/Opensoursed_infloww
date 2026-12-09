import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { invalidateFanvueChat } from "@/components/fanvue-manager/chatRead";
import { resolveChatTarget } from "@/hooks/useInboxRealtime";
import { useEventScopeOverride } from "@/contexts/ScopeContext";
import { parseReadFlip } from "@/lib/chatsCache";
import { eventBus, type EventEnvelope } from "@/lib/events";
import type { FanId } from "@/lib/fanId";

export function useFanvueLive(accountId: string) {
  const qc = useQueryClient();
  useEventScopeOverride(`model:${accountId}`);
  useEffect(() => {
    const refresh = (e: EventEnvelope, fanId: FanId | null | undefined) => {
      if (e.__account_id !== accountId) return;
      invalidateFanvueChat(qc, accountId, fanId);
    };
    const offs = [
      eventBus.on("api2_chat_message", (e: EventEnvelope) => {
        if (e.__account_id === accountId) {
          const target = resolveChatTarget(e as Parameters<typeof resolveChatTarget>[0]);
          if (target) refresh(e, target.fanId);
        }
      }),
      eventBus.on("chat_read_changed", (e: EventEnvelope) => {
        const flip = parseReadFlip(e.chat_read_changed);
        if (e.__account_id !== accountId || !flip) return;
        refresh(e, flip.fanId);
      }),
      eventBus.on("chat_message_deleted", (e: EventEnvelope) =>
        refresh(e, (e.chat_message_deleted as { fan_id?: FanId } | undefined)?.fan_id)),
    ];
    return () => {
      offs.forEach((off) => off());
    };
  }, [qc, accountId]);
}
