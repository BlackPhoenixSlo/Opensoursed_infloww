"use client";


import { useEffect, useMemo } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";

import {
  INITIAL_MSG_NOTIF, canPop, msgNotifReducer, type Action, type MsgNotifState,
} from "@/components/chat/msgNotif";
import {
  TOAST_TTL_MS, dmArrival, hasToast, patchToast, pushToast,
} from "@/components/toastStore";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { useInboxPickGate } from "@/hooks/useInboxPickGate";
import { resolveChatTarget, findFanChatRow, type ChatMessageEvent } from "@/hooks/useInboxRealtime";
import { ofUserNameKey } from "@/hooks/useOFUser";
import { eventBus, type EventEnvelope } from "@/lib/events";
import { fanIdFromParam, sameUserId, type FanId } from "@/lib/fanId";
import type { NotificationUser } from "@/lib/moneyRailStorage";
import { notificationHref } from "@/lib/notificationLink";
import type { NotifTypeKey } from "@/lib/notifSettings";
import { createStoredValue } from "@/lib/storageSync";

const STALE_MS = 5 * 60_000;

export const { read: readMsgNotifOn, use: useMsgNotifOn } = createStoredValue<boolean>(
  "chatterly:msg-notif:v1",
  "chatterly-msg-notif-change",
  true,
  (raw) => raw !== "0",
  (on) => (on ? "1" : "0"),
);

let owners = 0;
let state: MsgNotifState = INITIAL_MSG_NOTIF;

function dispatch(a: Action): MsgNotifState {
  state = msgNotifReducer(state, a);
  return state;
}

const visible = () => typeof document === "undefined" || document.visibilityState === "visible";

// While Msg notif is on and its screen is in front, it alone toasts inbound DMs; the global message/tip toast stays out.
export function msgNotifOwnsScreen(): boolean {
  return owners > 0 && visible();
}

function chatOpen(qc: QueryClient, aid: string, fanId: FanId): boolean {
  return qc.getQueryCache().findAll({ queryKey: ["messages", aid] })
    .some((q) => sameUserId(q.queryKey[2] as FanId, fanId) && q.isActive());
}

interface Arrived {
  aid: string;
  messageId: string;
  fanId: FanId;
  user: NotificationUser;
  text: string;
  typeKey: NotifTypeKey;
  hasText: boolean;
}

export function useMsgNotif(): void {
  const [on] = useMsgNotifOn();
  const qc = useQueryClient();
  const active = useActiveAccounts();
  const picked = useInboxPickGate();
  const creatorOf = useMemo(
    () => new Map(active.map((a) => [a.id, a.nickname || a.name || a.id])),
    [active],
  );

  useEffect(() => {
    if (!on) return;
    owners += 1;

    const pop = (n: Arrived) => {
      const creator = creatorOf.get(n.aid);
      if (!picked(n.aid, n.fanId)) return;
      if (!canPop({ on, visible: visible(), known: creator != null, chatOpen: chatOpen(qc, n.aid, n.fanId) })) return;
      const now = Date.now();
      const prev = state.live[n.aid];
      if (prev && !hasToast(n.aid, prev.toastId)) dispatch({ type: "gone", accountId: n.aid });
      const { out } = dispatch({
        type: "arrived", accountId: n.aid, messageId: n.messageId, hasText: n.hasText, at: now, ttlMs: TOAST_TTL_MS,
      });
      if (out.kind === "show") {
        pushToast({
          id: out.toastId,
          accountId: n.aid,
          typeKey: n.typeKey,
          rawType: n.typeKey,
          user: n.user,
          text: n.text,
          createdAt: now,
          bubble: false,
          href: notificationHref(n.aid, { ...n.user, id: n.fanId }),
          expiresAt: now + TOAST_TTL_MS,
          msgNotif: { creator: creator!, more: 0 },
        });
      } else if (out.kind === "more") {
        patchToast(n.aid, out.toastId, { msgNotif: { creator: creator!, more: out.more } });
      } else if (out.kind === "text") {
        patchToast(n.aid, out.toastId, { text: n.text, user: n.user });
      }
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
      owners -= 1;
      offs.forEach((off) => off());
    };
  }, [on, qc, creatorOf, picked]);
}
