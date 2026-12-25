"use client";


import { useEffect, useMemo, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { QueryClient } from "@tanstack/react-query";

import { useActiveModelGroupIds } from "@/contexts/ModelGroupContext";
import { useScope } from "@/contexts/ScopeContext";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { catchupDue, catchupToasts, readCatchup } from "@/lib/alertCatchup";
import { relayNow } from "@/lib/ageClock";
import { alertFresh, SALE_SOUND_FRESH_MS, saleSoundFresh } from "@/lib/alertFresh";
import { currentCellMap } from "@/lib/cellMap";
import { useDeferredMount } from "@/hooks/useDeferredMount";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { allowsDisplayedInbox } from "@/hooks/useInboxPickGate";
import { readMsgNotifOn } from "@/hooks/useMsgNotif";
import { useNotificationSettings } from "@/hooks/useNotificationSettings";
import { eventBus, type EventEnvelope } from "@/lib/events";
import { resolveChatTarget } from "@/hooks/useInboxRealtime";
import { isValidFanId, type FanId } from "@/lib/fanId";
import { inboxGroupStorageKey, readInboxPicks } from "@/lib/inboxGroupPicks";
import { groupIncludes } from "@/lib/modelGroups";
import { noteAlert, purchaseSeen, purchaseShown, purchaseShownAsNoted, watchTabAlerts } from "@/lib/alertTelemetry";
import { alertInScope, alertShows, fanInPickedSplit, gateWhy, isCardAlert, whenAllowed, whenDenied, type AlertCtx } from "@/lib/moneyAlertGate";
import { notificationHref } from "@/lib/notificationLink";
import { accountPlatform } from "@/lib/platform";
import { listenPushNotices, primePush, pushSupported, syncPush } from "@/lib/webPush";
import { playAlertOnce } from "@/lib/alertSounds";
import { arbitrateMsgNotif, eventCards } from "@/components/chat/msgNotif";
import { readSettings as readRailSettings, railVisibleOn, surfaceOf, type NotificationItem, type NotificationUser } from "@/lib/moneyRailStorage";
import { MONEY_ROWS_CAP, isMoney, moneyListKey, noteMoneyArrival } from "@/lib/notifText";
import {
  amountOf,
  markNotifHistoryResponded,
  patchNotifHistoryUser,
  platformOn,
  type NotifSettings,
  type NotifTypeKey,
} from "@/lib/notifSettings";
import {
  absorbed,
  chatBump,
  claimAllUnseen,
  claimUnseen,
  deliverPushNotice,
  dmArrival,
  idsOf,
  mirrorNotification,
  namedArrival,
  oneTip,
  pingNotification,
  purchaseArrival,
  pushedCard,
  readTip,
  resolveUsernameId,
  seedName,
  toastArrival,
  type Arrival,
  type PurchaseNotified,
} from "./toastStore";

const PUSH_REFRESH_MS = 10 * 60_000;
const caughtUp = new Map<string, number>();
const isBuy = (a: Arrival) => a.typeKey === "purchases";

const stOf = (env: EventEnvelope): number | undefined =>
  typeof env.__st === "number" && Number.isFinite(env.__st) ? env.__st : undefined;

function playSaleSound(s: NotifSettings, n: Arrival): void {
  if (!isMoney(n.typeKey) || !saleSoundFresh(n.createdMs)) return;
  if (s.enabled && s.sounds.sale.on && claimUnseen(`${n.accountId}#sound`, n.id)) {
    playAlertOnce(`${n.accountId}:${n.id}`, s.sounds.sale.sound, SALE_SOUND_FRESH_MS);
  }
}

type PendingMoneyEntry = { key: readonly unknown[]; rows: NotificationItem[]; seen: Set<string> };
const pendingMoneySeeds = new Map<QueryClient, Map<string, PendingMoneyEntry>>();
let moneyFlushBound = false;

function flushMoneySeeds(): void {
  if (!pendingMoneySeeds.size) return;
  const batches = [...pendingMoneySeeds.entries()];
  pendingMoneySeeds.clear();
  for (const [qc, byKey] of batches) {
    for (const { key, rows } of byKey.values()) {
      try {
        const prev = qc.getQueryData<NotificationItem[]>(key);
        if (!prev) continue;
        const merged: NotificationItem[] = [];
        for (let i = rows.length - 1; i >= 0; i--) merged.push(rows[i]);
        qc.setQueryData(key, [...merged, ...prev].slice(0, MONEY_ROWS_CAP));
      } catch (err) {
        console.error("[notif-delta] flush money seed failed", err);
        void qc.invalidateQueries({ queryKey: key, exact: true, refetchType: "none" });
      }
    }
  }
}

// Seed the SSE row into the rail's cached list (same id as OF's feed row); the history mirror alone loses a sale to DM churn.
function seedMoneyList(qc: QueryClient, n: Arrival): void {
  const key = moneyListKey(n.accountId, n.typeKey);
  if (!key) return;
  const prev = qc.getQueryData<NotificationItem[]>(key);
  const ids = idsOf(n);
  if (prev?.some((r) => ids.includes(String(r.id)))) return;
  const batching = !!eventBus.inBatch?.() && typeof eventBus.onBatchEnd === "function";
  const k = batching ? key.join("\0") : "";
  const byKey = batching ? pendingMoneySeeds.get(qc) : undefined;
  const entry = byKey?.get(k);
  if (entry && ids.some((id) => entry.seen.has(id))) return;
  noteMoneyArrival(n.accountId, n.id);
  if (!prev) return;
  const row: NotificationItem = {
    id: n.id,
    type: n.rawType,
    text: n.historyText ?? n.text,
    createdAt: new Date(n.createdMs).toISOString(),
    user: n.user,
    replacePairs: n.replacePairs,
    ...amountOf(n),
  };
  if (batching) {
    if (!moneyFlushBound) {
      moneyFlushBound = true;
      eventBus.onBatchEnd(flushMoneySeeds);
    }
    let map = byKey;
    if (!map) {
      map = new Map();
      pendingMoneySeeds.set(qc, map);
    }
    if (entry) {
      entry.rows.push(row);
      for (const id of ids) entry.seen.add(id);
    } else {
      map.set(k, { key, rows: [row], seen: new Set(ids) });
    }
    return;
  }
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
  const active = useActiveAccounts(true);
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
  const accountOf = useMemo(() => new Map(active.map((a) => [a.id, a])), [active]);
  const settingsFor = useMemo(() => {
    const off = { ...settings, enabled: false };
    return (aid: string) => (platformOn(settings, accountOf.get(aid)) ? settings : off);
  }, [accountOf, settings]);
  const groupIds = useActiveModelGroupIds();
  const employeeKey = useEmployeeKey();
  const alertCtx = useMemo(() => {
    const inGroup = groupIncludes(groupIds, accountId);
    const picksKey = employeeKey === null ? null : inboxGroupStorageKey(employeeKey);
    return (): AlertCtx => ({
      activeIds, targets: currentTargets.current, inGroup, displayed: allowsDisplayedInbox,
      inSplit: (aid, fanId, resolvedHere) => fanInPickedSplit(qc, readInboxPicks(picksKey), aid, fanId, resolvedHere),
    });
  }, [qc, activeIds, groupIds, accountId, employeeKey]);

  useEffect(() => {
    // Listener runs with the master toggle off: the history mirror feeds the bell and the rail; only pings are gated.
    const take = (aid: string | undefined, arr: unknown, seenAt: number | undefined) => {
      const inScope = !!aid && targetIds.includes(aid);
      if (!aid || (!inScope && !activeIds.has(aid))) return;
      if (!Array.isArray(arr)) return;
      const card = eventCards();

      for (const raw of arr) {
        const frame = toastArrival(aid, raw, seenAt);
        if (!frame) continue;
        const money = isMoney(frame.typeKey);
        if (!alertInScope(alertCtx(), aid, isCardAlert(money, frame.newSubscriber, frame.user.id))) continue;
        if (frame.user.id != null) seedName(qc, aid, frame.user.id, frame.user);
        const deliver = (arrival: Arrival) => {
          const { id, typeKey, user } = arrival;

          // No notif-list refetch: arrivals are mirrored locally; re-reading OF would cost 2 calls per model per event.
          if (!absorbed(arrival)) {
            mirrorNotification(arrival);
            seedMoneyList(qc, arrival);
          }

          const ping = (resolvedId: FanId | null | undefined) => {
            const show = () => {
              const resolved = resolvedId == null ? arrival : { ...arrival, user: { ...user, id: resolvedId },
                href: notificationHref(aid, { ...user, id: resolvedId }, { refresh: money }) };
              const fresh = claimAllUnseen(resolved);
              const toasted = fresh && pingNotification(settingsFor(aid), resolved);
              playSaleSound(settingsFor(aid), resolved);
              const carded = isCardAlert(money, arrival.newSubscriber, resolved.user.id) && card(resolved, resolved.createdMs);
              if (isBuy(resolved) && (toasted || carded || fresh)) noteAlert(aid, resolved.id, toasted || carded ? undefined : "off");
            };
            whenAllowed(alertShows(alertCtx(), { aid, money, newSubscriber: arrival.newSubscriber, fanId: resolvedId, resolvedHere: user.id == null }), show);
          };
          if (user.id == null && user.username && !eventBus.isPaused()) {
            resolveUsernameId(aid, user.username, qc).then((resolvedId) => {
              ping(resolvedId);
              if (resolvedId == null) return;
              patchNotifHistoryUser(aid, id, { id: resolvedId });
              patchMoneyListUser(qc, aid, typeKey, id, { id: resolvedId });
            });
          } else {
            ping(user.id);
          }
        };
        deliver(oneTip(namedArrival(qc, frame), seenAt, deliver));
      }
    };
    const off = eventBus.on("toasts", (env: EventEnvelope) => take(env.__account_id, (env as { toasts?: unknown }).toasts, stOf(env)));
    const offResync = eventBus.on("resync", (env: EventEnvelope) => {
      const named = Array.isArray(env.accounts) ? env.accounts.map(String) : [];
      const placed = typeof env.cell === "string" && !env.__account_id ? currentCellMap()?.accounts.filter((a) => a.cell === env.cell).map((a) => a.account_id) ?? [] : [];
      const now = Date.now();
      const ctx = alertCtx();
      for (const aid of catchupDue(caughtUp, [...named, ...placed].filter((id) => activeIds.has(id) && ctx.inGroup(id)), now)) {
        caughtUp.set(aid, now);
        void readCatchup(qc, aid).then((rows) => {
          for (const row of catchupToasts(rows, relayNow())) take(aid, [row], Date.parse(row.createdAt as string));
        });
      }
    });
    return () => { off(); offResync(); };
  }, [qc, settingsFor, targetIds, activeIds, alertCtx]);

  useEffect(() => {
    // OF `toasts` does not carry DMs; mirror them here. Only a fan's inbound DM pings.
    const off = eventBus.on("api2_chat_message", (env: EventEnvelope) => {
      const card = eventCards();
      const target = resolveChatTarget(
        env as unknown as Parameters<typeof resolveChatTarget>[0],
      );
      if (!target) return;
      const { accountId: aid, isOutbound } = target;
      const tip = !!target.msg.isTip;
      if (isOutbound) return;
      if (tip ? !activeIds.has(aid) : !targetIds.includes(aid)) return;

      const frame = dmArrival(target, accountPlatform(accountOf.get(aid) ?? {}));
      if (frame.user.id != null) seedName(qc, aid, frame.user.id, frame.user);
      const s = settingsFor(aid);
      const deliver = (arrival: Arrival) => {
        if (!absorbed(arrival)) {
          mirrorNotification(arrival);
          if (tip) seedMoneyList(qc, arrival);
        }
        if (tip) {
          whenAllowed(alertShows(alertCtx(), { aid, money: true, fanId: target.fanId }), () => {
            if (alertFresh(target.msg.createdAt) && claimAllUnseen(arrival)) pingNotification(s, arrival);
            playSaleSound(s, arrival);
            card(arrival, target.msg.createdAt);
          });
        } else if (alertFresh(target.msg.createdAt) && allowsDisplayedInbox(aid, target.fanId) && claimUnseen(aid, arrival.id)) {
          arbitrateMsgNotif({ kind: "stream", settings: s, arrival });
        }
      };
      deliver(tip ? oneTip(namedArrival(qc, frame), stOf(env), deliver) : namedArrival(qc, frame));
    });
    return off;
  }, [qc, accountOf, settingsFor, targetIds, activeIds, alertCtx]);

  useEffect(() => {
    return eventBus.on("chat_bumped", (env: EventEnvelope) => {
      const b = chatBump(env);
      if (!b?.isTip) return;
      const card = eventCards();
      const { accountId: aid, fanId, messageId, createdAt } = b;
      const tip = readTip(namedArrival(qc, dmArrival({ accountId: aid, fanId, fromId: fanId, msg: { id: messageId, isTip: true, createdAt } }, accountPlatform(accountOf.get(aid) ?? {}))));
      whenAllowed(alertShows(alertCtx(), { aid, money: true, fanId }), () => card(tip, createdAt, true));
    });
  }, [qc, accountOf, alertCtx]);

  useEffect(() => eventBus.on("chat_responded", (env: EventEnvelope) => {
    const r = env.chat_responded as { fan_id?: FanId; by?: string; at?: number } | undefined;
    if (env.__account_id && isValidFanId(r?.fan_id)) {
      markNotifHistoryResponded(env.__account_id, r.fan_id, r.by ?? "", typeof r.at === "number" ? r.at : undefined);
    }
  }), []);

  useEffect(() => {
    // The only money event with no push path of its own; fed off OF's live new_message frame and the purchases feed, not the late transactions ledger.
    const off = eventBus.on("purchase_notified", (env: EventEnvelope) => {
      const aid = env.__account_id;
      if (!aid || !activeIds.has(aid)) return;
      const p = env.purchase_notified as Partial<PurchaseNotified> | undefined;
      const fanId = p?.fan_id;
      if (!p?.notif_id || !isValidFanId(fanId)) return;

      const seen = purchaseSeen(aid, p, stOf(env), eventBus.isPaused());

      // notif_id is OF's real id: the rail and bell dedupe on it, so this ping and the feed row collapse into one.
      const arrival = namedArrival(qc, purchaseArrival(aid, { ...p, notif_id: p.notif_id, fan_id: fanId }, accountPlatform(accountOf.get(aid) ?? {})));
      mirrorNotification(arrival);
      const card = eventCards();
      const ctx = alertCtx();
      const gate = { aid, money: true, fanId };
      const v = alertShows(ctx, gate);
      whenAllowed(v, () => {
        const fresh = claimUnseen(aid, arrival.id);
        const toasted = fresh && pingNotification(settingsFor(aid), arrival);
        playSaleSound(settingsFor(aid), arrival);
        const carded = card(arrival, p.created_at);
        if (toasted || carded) purchaseShown(arrival.id, seen);
        else if (fresh) purchaseShown(arrival.id, seen, "off");
        else purchaseShownAsNoted(arrival.id, seen);
      });
      whenDenied(v, () => purchaseShownAsNoted(arrival.id, seen, gateWhy(ctx, gate)));
      seedMoneyList(qc, arrival);
    });
    return off;
  }, [qc, accountOf, settingsFor, activeIds, alertCtx]);

  useEffect(() => {
    return listenPushNotices((raw) =>
      deliverPushNotice(raw, settingsFor,
        (a) => alertInScope(alertCtx(), a.accountId, isCardAlert(isMoney(a.typeKey), a.newSubscriber, a.user.id)),
        (a) => {
          const money = isMoney(a.typeKey);
          const v = alertShows(alertCtx(), { aid: a.accountId, money, newSubscriber: a.newSubscriber, fanId: a.user.id, anyFan: true });
          const pushed = isCardAlert(money, a.newSubscriber, a.user.id) ? pushedCard(a) : null;
          if (pushed) {
            const card = eventCards();
            whenAllowed(v, () => {
              playSaleSound(settingsFor(pushed.accountId), pushed);
              if (card(pushed, pushed.createdMs, true) && isBuy(pushed)) noteAlert(pushed.accountId, pushed.id);
            });
          }
          return v === true && !money ? arbitrateMsgNotif({ kind: "push", arrival: a }) : v;
        },
        (a, toasted) => { if (isBuy(a)) noteAlert(a.accountId, a.id, toasted ? undefined : "off"); }));
  }, [settingsFor, alertCtx]);

  useEffect(() => watchTabAlerts({
    rail: () => railVisibleOn(readRailSettings(), surfaceOf(window.location.pathname)),
    msgNotif: readMsgNotifOn,
  }), []);

  useEffect(() => {
    if (!ready) return;
    void primePush();
  }, [ready]);
  useEffect(() => {
    if (!ready || !pushSupported()) return;
    void syncPush(settings);
    let forcedAt = Date.now();
    const force = () => { forcedAt = Date.now(); void syncPush(settings, { force: true }); };
    const onVisible = () => {
      if (document.visibilityState !== "visible") return;
      if (Date.now() - forcedAt >= PUSH_REFRESH_MS) force();
      else void syncPush(settings);
    };
    let was: boolean | null = null;
    const offStream = eventBus.onStateChange((up) => {
      if (up && was === false && document.visibilityState === "visible") force();
      was = up;
    });
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      offStream();
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [ready, settings]);
}
