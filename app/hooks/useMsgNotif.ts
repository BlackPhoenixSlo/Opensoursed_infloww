"use client";


import { useEffect, useMemo } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";

import {
  arbitrateMsgNotif, canPop, clearMsgNotif, msgNotifVisible, ownMsgNotifScreen, type MsgNotifArrival,
} from "@/components/chat/msgNotif";
import { dmArrival } from "@/components/toastStore";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { resolveChatTarget, findFanChatRow, type ChatMessageEvent } from "@/hooks/useInboxRealtime";
import { ofUserNameKey } from "@/hooks/useOFUser";
import { eventBus, type EventEnvelope } from "@/lib/events";
import { fanIdFromParam, sameUserId, type FanId } from "@/lib/fanId";
import type { NotificationUser } from "@/lib/moneyRailStorage";
import { createStoredValue } from "@/lib/storageSync";

const STALE_MS = 5 * 60_000;

export const { read: readMsgNotifOn, use: useMsgNotifOn } = createStoredValue<boolean>(
  "chatterly:msg-notif:v1",
  "chatterly-msg-notif-change",
  true,
  (raw) => raw !== "0",
  (on) => (on ? "1" : "0"),
);

function chatOpen(qc: QueryClient, aid: string, fanId: FanId): boolean {
  return qc.getQueryCache().findAll({ queryKey: ["messages", aid] })
    .some((q) => sameUserId(q.queryKey[2] as FanId, fanId) && q.isActive());
}

const allowAll = () => true;

export function useMsgNotif({
  allows: picked = allowAll, scopeKey, group,
}: { allows?: (aid: string, fanId: FanId) => boolean; scopeKey?: string; group?: number | null } = {}): void {
  const [on] = useMsgNotifOn();
  const qc = useQueryClient();
  const active = useActiveAccounts();
  const creatorOf = useMemo(
    () => new Map(active.map((a) => [a.id, a.nickname || a.name || a.id])),
    [active],
  );

  useEffect(() => clearMsgNotif, [scopeKey, group]);

  useEffect(() => {
    if (!on) return;
    const release = ownMsgNotifScreen();

    const pop = (n: MsgNotifArrival) => {
      const creator = creatorOf.get(n.aid);
      if (creator == null || !picked(n.aid, n.fanId)) return;
      if (!canPop({ visible: msgNotifVisible(), chatOpen: chatOpen(qc, n.aid, n.fanId) })) return;
      arbitrateMsgNotif({ kind: "red", arrival: n, creator });
    };

    const offs = [
      eventBus.on("api2_chat_message", (env: EventEnvelope) => {
        const target = resolveChatTarget(env as unknown as ChatMessageEvent);
        if (!target || target.isOutbound || target.msg.id == null) return;
        const a = dmArrival(target);
        if (Math.abs(Date.now() - a.createdMs) > STALE_MS) return;
        pop({
          aid: target.accountId, messageId: String(target.msg.id), fanId: target.fanId,
          user: a.user, text: a.text, typeKey: a.typeKey ?? "message", hasText: true,
        });
      }),
      eventBus.on("chat_bumped", (env: EventEnvelope) => {
        const b = env.chat_bumped as { fan_id?: unknown; message_id?: unknown } | undefined;
        const aid = env.__account_id;
        const fanId = typeof b?.fan_id === "string" ? fanIdFromParam(b.fan_id) : null;
        if (!aid || fanId == null || typeof b?.message_id !== "string" || !b.message_id) return;
        const cached = qc.getQueryData<NotificationUser | null>(ofUserNameKey(aid, fanId))
          ?? findFanChatRow(qc, aid, fanId)?.withUser;
        pop({
          aid, messageId: b.message_id, fanId,
          user: {
            id: fanId,
            name: cached?.name || cached?.username || undefined,
            username: cached?.username ?? undefined,
            avatar: cached?.avatar ?? undefined,
          },
          text: "New message", typeKey: "message", hasText: false,
        });
      }),
    ];
    return () => {
      release();
      offs.forEach((off) => off());
    };
  }, [on, qc, creatorOf, picked]);
}
