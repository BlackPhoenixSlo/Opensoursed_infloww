"use client";


import { useEffect, useMemo, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { QueryClient } from "@tanstack/react-query";

import { useActiveModelGroupIds } from "@/contexts/ModelGroupContext";
import { useScope } from "@/contexts/ScopeContext";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { alertFresh, SALE_SOUND_FRESH_MS, saleSoundFresh } from "@/lib/alertFresh";
import { useDeferredMount } from "@/hooks/useDeferredMount";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { allowsDisplayedInbox } from "@/hooks/useInboxPickGate";
import { useNotificationSettings } from "@/hooks/useNotificationSettings";
import { eventBus, type EventEnvelope } from "@/lib/events";
import { resolveChatTarget } from "@/hooks/useInboxRealtime";
import { isValidFanId, type FanId } from "@/lib/fanId";
import { inboxGroupStorageKey, readInboxPicks } from "@/lib/inboxGroupPicks";
import { groupIncludes } from "@/lib/modelGroups";
import { fanInPickedSplit, whenAllowed, type Verdict } from "@/lib/moneyAlertGate";
import { notificationHref } from "@/lib/notificationLink";
import { listenPushNotices, primePush, pushSupported, syncPush } from "@/lib/webPush";
import { playAlertOnce } from "@/lib/alertSounds";
import { arbitrateMsgNotif } from "@/components/chat/msgNotif";
import type { NotificationItem, NotificationUser } from "@/lib/moneyRailStorage";
import { MONEY_ROWS_CAP, isMoney, moneyListKey, noteMoneyArrival } from "@/lib/notifText";
import {
  markNotifHistoryResponded,
  patchNotifHistoryUser,
  platformOn,
  type NotifSettings,
  type NotifTypeKey,
} from "@/lib/notifSettings";
import {
  claimUnseen,
  deliverPushNotice,
  dmArrival,
  mirrorNotification,
  namedArrival,
  pingNotification,
  purchaseArrival,
  resolveUsernameId,
  seedName,
  toastArrival,
  type Arrival,
  type PurchaseNotified,
} from "./toastStore";

function playSaleSound(s: NotifSettings, n: Arrival): void {
  if (!isMoney(n.typeKey) || !saleSoundFresh(n.createdMs)) return;
  if (s.enabled && s.sounds.sale.on && claimUnseen(`${n.accountId}#sound`, n.id)) {
    playAlertOnce(`${n.accountId}:${n.id}`, s.sounds.sale.sound, SALE_SOUND_FRESH_MS);
  }
}

// Seed the SSE row into the rail's cached list (same id as OF's feed row); the history mirror alone loses a sale to DM churn.
function seedMoneyList(qc: QueryClient, n: Arrival): void {
  const key = moneyListKey(n.accountId, n.typeKey);
  if (!key) return;
  const prev = qc.getQueryData<NotificationItem[]>(key);
  if (prev?.some((r) => String(r.id) === n.id)) return;
  noteMoneyArrival(n.accountId, n.id);
  if (!prev) return;
  const row: NotificationItem = {
    id: n.id,
    type: n.rawType,
    text: n.historyText ?? n.text,
    createdAt: new Date(n.createdMs).toISOString(),
    user: n.user,
    replacePairs: n.replacePairs,
  };
  qc.setQueryData(key, [row, ...prev].slice(0, MONEY_ROWS_CAP));
}

function patchMoneyListUser(
  qc: QueryClient, aid: string, typeKey: NotifTypeKey | null, id: string, patch: Partial<NotificationUser>,
): void {
  const key = moneyListKey(aid, typeKey);
  const prev = key && qc.getQueryData<NotificationItem[]>(key);
  const i = prev ? prev.findIndex((r) => String(r.id) === id) : -1;
  if (!key || !prev || i < 0) return;
  const next = prev.slice();
  next[i] = { ...next[i], user: { ...next[i].user, ...patch } };
  qc.setQueryData(key, next);
}

export function useNotificationDelta(): void {
  const { accountId } = useScope();
  const active = useActiveAccounts();
  const { settings } = useNotificationSettings();
  const ready = useDeferredMount(1_500);
  const qc = useQueryClient();

  const targetIds = useMemo<string[]>(
    () => (accountId ? [accountId] : active.map((a) => a.id)),
    [accountId, active],
  );
  const currentTargets = useRef(targetIds);
  useEffect(() => { currentTargets.current = targetIds; }, [targetIds]);
  const activeIds = useMemo(() => new Set(active.map((a) => a.id)), [active]);
  const settingsFor = useMemo(() => {
    const accountOf = new Map(active.map((a) => [a.id, a]));
    const off = { ...settings, enabled: false };
    return (aid: string) => (platformOn(settings, accountOf.get(aid)) ? settings : off);
  }, [active, settings]);
  const groupIds = useActiveModelGroupIds();
  const employeeKey = useEmployeeKey();
  const moneyShows = useMemo(() => {
    const inGroup = groupIncludes(groupIds, accountId);
    const picksKey = employeeKey === null ? null : inboxGroupStorageKey(employeeKey);
    return (aid: string, fanId: FanId | null | undefined, resolvedHere = false): Verdict =>
      activeIds.has(aid) && inGroup(aid) && (fanId == null
        ? currentTargets.current.includes(aid) && allowsDisplayedInbox(aid, null)
        : fanInPickedSplit(qc, readInboxPicks(picksKey), aid, fanId, resolvedHere));
  }, [qc, activeIds, groupIds, accountId, employeeKey]);

  useEffect(() => {
    if (!ready) return;
    // Listener runs with the master toggle off: the history mirror feeds the bell and the rail; only pings are gated.
    const off = eventBus.on("toasts", (env: EventEnvelope) => {
      const aid = env.__account_id;
      const inScope = !!aid && targetIds.includes(aid);
      if (!aid || (!inScope && !activeIds.has(aid))) return;
      const arr = (env as { toasts?: unknown }).toasts;
      if (!Array.isArray(arr)) return;

      for (const raw of arr) {
        const frame = toastArrival(aid, raw);
        if (!frame) continue;
        const money = isMoney(frame.typeKey);
        if (money ? !activeIds.has(aid) : !inScope) continue;
        if (frame.user.id != null) seedName(qc, aid, frame.user.id, frame.user);
        const arrival = namedArrival(qc, frame);
        const { id, typeKey, user } = arrival;

        // No notif-list refetch: arrivals are mirrored locally; re-reading OF would cost 2 calls per model per event.
        mirrorNotification(arrival);
        seedMoneyList(qc, arrival);

        const ping = (resolvedId: FanId | null | undefined) => {
          const show = () => {
            const resolved = resolvedId == null ? arrival : { ...arrival, user: { ...user, id: resolvedId },
              href: notificationHref(aid, { ...user, id: resolvedId }, { refresh: money }) };
            if (claimUnseen(aid, id)) pingNotification(settingsFor(aid), resolved);
            playSaleSound(settingsFor(aid), resolved);
          };
          if (money) whenAllowed(moneyShows(aid, resolvedId, user.id == null), show);
          else if (currentTargets.current.includes(aid) && allowsDisplayedInbox(aid, resolvedId)) show();
        };
        if (user.id == null && user.username) {
          resolveUsernameId(aid, user.username, qc).then((resolvedId) => {
            ping(resolvedId);
            if (resolvedId == null) return;
            patchNotifHistoryUser(aid, id, { id: resolvedId });
            patchMoneyListUser(qc, aid, typeKey, id, { id: resolvedId });
          });
        } else {
          ping(user.id);
        }
      }
    });
    return off;
  }, [qc, settingsFor, ready, targetIds, activeIds, moneyShows]);

  useEffect(() => {
    if (!ready) return;
    // OF `toasts` does not carry DMs; mirror them here. Only a fan's inbound DM pings.
    const off = eventBus.on("api2_chat_message", (env: EventEnvelope) => {
      const target = resolveChatTarget(
        env as unknown as Parameters<typeof resolveChatTarget>[0],
      );
      if (!target) return;
      const { accountId: aid, isOutbound } = target;
      if (isOutbound) return;
      if (!targetIds.includes(aid)) return;

      const frame = dmArrival(target);
      if (frame.user.id != null) seedName(qc, aid, frame.user.id, frame.user);
      const arrival = namedArrival(qc, frame);
      const { id } = arrival;

      const s = settingsFor(aid);
      mirrorNotification(arrival);
      if (alertFresh(target.msg.createdAt) && allowsDisplayedInbox(aid, target.fanId) && claimUnseen(aid, id)) {
        arbitrateMsgNotif({ kind: "stream", settings: s, arrival });
      }
    });
    return off;
  }, [qc, settingsFor, ready, targetIds]);

  useEffect(() => eventBus.on("chat_responded", (env: EventEnvelope) => {
    const r = env.chat_responded as { fan_id?: FanId; by?: string; at?: number } | undefined;
    if (env.__account_id && isValidFanId(r?.fan_id)) {
      markNotifHistoryResponded(env.__account_id, r.fan_id, r.by ?? "", typeof r.at === "number" ? r.at : undefined);
    }
  }), []);

  useEffect(() => {
    if (!ready) return;
    // The only money event with no push path of its own; fed off OF's live new_message frame and the purchases feed, not the late transactions ledger.
    const off = eventBus.on("purchase_notified", (env: EventEnvelope) => {
      const aid = env.__account_id;
      if (!aid || !activeIds.has(aid)) return;
      const p = env.purchase_notified as Partial<PurchaseNotified> | undefined;
      const fanId = p?.fan_id;
      if (!p?.notif_id || !isValidFanId(fanId)) return;

      // notif_id is OF's real id: the rail and bell dedupe on it, so this ping and the feed row collapse into one.
      const arrival = namedArrival(qc, purchaseArrival(aid, { ...p, notif_id: p.notif_id, fan_id: fanId }));
      mirrorNotification(arrival);
      whenAllowed(moneyShows(aid, fanId), () => {
        if (claimUnseen(aid, arrival.id)) pingNotification(settingsFor(aid), arrival);
        playSaleSound(settingsFor(aid), arrival);
      });
      seedMoneyList(qc, arrival);
    });
    return off;
  }, [qc, settingsFor, ready, targetIds, activeIds, moneyShows]);

  useEffect(() => {
    if (!ready) return;
    return listenPushNotices((raw) =>
      deliverPushNotice(raw,
        (aid, a) => ((isMoney(a.typeKey) ? activeIds.has(aid) : targetIds.includes(aid)) ? settingsFor(aid) : null),
        (a) => isMoney(a.typeKey) ? moneyShows(a.accountId, a.user.id)
          : (a.user.id == null || allowsDisplayedInbox(a.accountId, a.user.id)) && arbitrateMsgNotif({ kind: "push", arrival: a })));
  }, [settingsFor, ready, targetIds, activeIds, moneyShows]);

  useEffect(() => {
    if (!ready) return;
    void primePush();
  }, [ready]);
  useEffect(() => {
    if (!ready || !pushSupported()) return;
    void syncPush(settings);
    const again = () => { if (document.visibilityState === "visible") void syncPush(settings, { force: true }); };
    let was: boolean | null = null;
    const offStream = eventBus.onStateChange((up) => {
      if (up && was === false) again();
      was = up;
    });
    document.addEventListener("visibilitychange", again);
    return () => {
      offStream();
      document.removeEventListener("visibilitychange", again);
    };
  }, [ready, settings]);
}
