"use client";


import { useEffect, useMemo } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";

import {
  arbitrateMsgNotif, canPop, clearMsgNotif, creatorLabels, msgNotifVisible, ownMsgNotifScreen, type MsgNotifArrival,
} from "@/components/chat/msgNotif";
import { dmArrival, knownFanUser, namedArrival } from "@/components/toastStore";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { useNotificationSettings } from "@/hooks/useNotificationSettings";
import { resolveChatTarget, type ChatMessageEvent } from "@/hooks/useInboxRealtime";
import { alertFresh } from "@/lib/alertFresh";
import { eventBus, type EventEnvelope } from "@/lib/events";
import { fanIdFromParam, sameUserId, type FanId } from "@/lib/fanId";
import { accountPlatform, isPlatform } from "@/lib/platform";
import { createStoredValue } from "@/lib/storageSync";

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
  allows: picked = allowAll, scopeKey, pickKey,
}: { allows?: (aid: string, fanId: FanId) => boolean; scopeKey?: string; pickKey?: string } = {}): void {
  const [on] = useMsgNotifOn();
  const qc = useQueryClient();
  const active = useActiveAccounts();
  const { settings } = useNotificationSettings();
  const creatorOf = useMemo(() => {
    const labels = creatorLabels(active);
    return new Map(active.flatMap((a) => {
      const p = accountPlatform(a);
      return isPlatform(p) && settings.platforms[p] ? [[a.id, labels.get(a.id) ?? a.id] as const] : [];
    }));
  }, [active, settings.platforms]);

  useEffect(() => clearMsgNotif, [scopeKey, pickKey]);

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
        if (!alertFresh(target.msg.createdAt)) return;
        const a = namedArrival(qc, dmArrival(target));
        pop({
          aid: target.accountId, messageId: String(target.msg.id), fanId: target.fanId,
          user: a.user, text: a.text, typeKey: a.typeKey ?? "message", hasText: true,
        });
      }),
      eventBus.on("chat_bumped", (env: EventEnvelope) => {
        const b = env.chat_bumped as { fan_id?: unknown; message_id?: unknown; created_at?: unknown } | undefined;
        const aid = env.__account_id;
        const fanId = typeof b?.fan_id === "string" ? fanIdFromParam(b.fan_id) : null;
        if (!aid || fanId == null || typeof b?.message_id !== "string" || !b.message_id) return;
        if (!alertFresh(b.created_at)) return;
        pop({
          aid, messageId: b.message_id, fanId,
          user: knownFanUser(qc, aid, fanId, { id: fanId }),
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
