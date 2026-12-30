"use client";


import { useEffect, useMemo, useSyncExternalStore } from "react";
import { hashKey, useQueryClient, type QueryClient } from "@tanstack/react-query";

import {
  arbitrateMsgNotif, canPop, clearMsgNotif, creatorLabels, msgNotifVisible, ownMsgNotifScreen,
} from "@/components/chat/msgNotif";
import { chatBump, dmArrival, knownFanUser, namedArrival } from "@/components/toastStore";
import { useActiveModelGroupIds } from "@/contexts/ModelGroupContext";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { useNotificationSettings } from "@/hooks/useNotificationSettings";
import { resolveChatTarget, type ChatMessageEvent } from "@/hooks/useInboxRealtime";
import { alertFresh } from "@/lib/alertFresh";
import { chatTogglesInSettings } from "@/lib/chatToggles";
import { eventBus, type EventEnvelope } from "@/lib/events";
import { type FanId } from "@/lib/fanId";
import { INBOX_GROUP_EVENT, inboxGroupStorageKey } from "@/lib/inboxGroupPicks";
import { platformOn } from "@/lib/notifSettings";
import { accountPlatform } from "@/lib/platformTable";
import { splitInboxKey } from "@/lib/splitInbox";
import { createStoredValue, readStored, subscribeToStorage } from "@/lib/storageSync";

const msgNotifStored = createStoredValue<boolean>(
  "chatterly:msg-notif:v1",
  "chatterly-msg-notif-change",
  true,
  (raw) => raw !== "0",
  (on) => (on ? "1" : "0"),
);
export const readMsgNotifOn = (): boolean => chatTogglesInSettings() || msgNotifStored.read();
export function useMsgNotifOn(): [boolean, (on: boolean) => void] {
  const [on, setOn] = msgNotifStored.use();
  return [chatTogglesInSettings() || on, setOn];
}

function chatOpen(qc: QueryClient, aid: string, fanId: FanId): boolean {
  const cache = qc.getQueryCache();
  if (cache.get(hashKey(["messages", aid, fanId]))?.isActive()) return true;
  const alt = typeof fanId === "number" ? String(fanId)
    : /^\d+$/.test(fanId) && Number.isSafeInteger(Number(fanId)) ? Number(fanId) : null;
  return alt !== null && !!cache.get(hashKey(["messages", aid, alt]))?.isActive();
}

const allowAll = () => true;
const onPicks = subscribeToStorage(INBOX_GROUP_EVENT);
const SPLIT_KEY = splitInboxKey(null)[0];

function useMoneyGateKey(): string {
  const employeeKey = useEmployeeKey();
  const picksKey = employeeKey === null ? null : inboxGroupStorageKey(employeeKey);
  const picks = useSyncExternalStore(onPicks, () => readStored(picksKey), () => null);
  const group = useActiveModelGroupIds();
  return JSON.stringify([group && [...group].sort(), picks]);
}

function clearOnSplitChange(qc: QueryClient): () => void {
  const cache = qc.getQueryCache();
  const seen = new Map(cache.findAll({ queryKey: [SPLIT_KEY] }).map((q) => [q.queryHash, q.state.data]));
  return cache.subscribe((e) => {
    if (e.type !== "updated" || e.query.queryKey[0] !== SPLIT_KEY) return;
    const prev = seen.get(e.query.queryHash);
    seen.set(e.query.queryHash, e.query.state.data);
    if (prev !== undefined && prev !== e.query.state.data) clearMsgNotif();
  });
}

export function useMsgNotif({
  allows: picked = allowAll, scopeKey, pickKey,
}: { allows?: (aid: string, fanId: FanId) => boolean; scopeKey?: string; pickKey?: string } = {}): void {
  const [on] = useMsgNotifOn();
  const qc = useQueryClient();
  const active = useActiveAccounts();
  const { settings } = useNotificationSettings();
  const creatorOf = useMemo(() => creatorLabels(active), [active]);
  const allowedKey = active.filter((a) => platformOn(settings, a)).map((a) => a.id).join("\n");
  const platformAllowed = useMemo(() => new Set(allowedKey.split("\n")), [allowedKey]);

  const moneyGateKey = useMoneyGateKey();

  useEffect(() => clearMsgNotif, [scopeKey, pickKey, on, moneyGateKey]);
  useEffect(() => (on ? clearOnSplitChange(qc) : undefined), [on, qc]);

  useEffect(() => {
    if (!on) return;
    const release = ownMsgNotifScreen({ creatorOf, platformAllowed });

    const accountById = new Map(active.map((a) => [a.id, a]));
    const eligibleCreator = (aid: string, fanId: FanId): string | null => {
      const creator = creatorOf.get(aid);
      if (creator == null || !platformAllowed.has(aid) || !picked(aid, fanId)) return null;
      return canPop({ visible: msgNotifVisible(), chatOpen: chatOpen(qc, aid, fanId) }) ? creator : null;
    };

    const offs = [
      eventBus.on("api2_chat_message", (env: EventEnvelope) => {
        const target = resolveChatTarget(env as unknown as ChatMessageEvent);
        if (!target || target.isOutbound || target.msg.id == null || target.msg.isTip) return;
        if (!alertFresh(target.msg.createdAt)) return;
        const creator = eligibleCreator(target.accountId, target.fanId);
        if (creator == null) return;
        const a = namedArrival(qc, dmArrival(target, accountPlatform(accountById.get(target.accountId) ?? {})));
        arbitrateMsgNotif({ kind: "red", creator, arrival: {
          aid: target.accountId, messageId: String(target.msg.id), fanId: target.fanId,
          user: a.user, text: a.text, typeKey: a.typeKey ?? "message", hasText: true,
        } });
      }),
      eventBus.on("chat_bumped", (env: EventEnvelope) => {
        const b = chatBump(env);
        if (!b || b.isTip || !alertFresh(b.createdAt)) return;
        const { accountId: aid, fanId } = b;
        const creator = eligibleCreator(aid, fanId);
        if (creator == null) return;
        arbitrateMsgNotif({ kind: "red", creator, arrival: {
          aid, messageId: b.messageId, fanId,
          user: knownFanUser(qc, aid, fanId, { id: fanId }),
          text: "New message", typeKey: "message", hasText: false,
        } });
      }),
    ];
    return () => {
      release();
      offs.forEach((off) => off());
    };
  }, [on, qc, active, creatorOf, platformAllowed, picked]);
}
