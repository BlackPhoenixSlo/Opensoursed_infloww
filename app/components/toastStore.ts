import { whenAllowed, type Verdict } from "@/lib/moneyAlertGate";
import { useSyncExternalStore } from "react";
import { notifyManager, type QueryClient } from "@tanstack/react-query";

import { relay } from "@/lib/relay";
import { registerIdentityReset } from "@/lib/identityReset";
import { eventBus } from "@/lib/events";
import { scheduleDeferredNotify, scheduleStoreNotify } from "@/lib/frameNotify";
import { relayNow } from "@/lib/ageClock";
import { fanIdFromParam, isValidFanId, sameUserId, type FanId } from "@/lib/fanId";
import type { NotificationUser } from "@/lib/moneyRailStorage";
import { findOFUserByUsername, mergeOFUserName, ofUserNameKey, parseOfUserNameKey, type OFUserName } from "@/hooks/useOFUser";
import { findFanChatRow, toUtcIso, type ChatTarget } from "@/hooks/useInboxRealtime";
import { fanSources, pickFanName } from "@/lib/fanName";
import { FAN_TAB_PARAM, fanTabOf, notificationHref } from "@/lib/notificationLink";
import { osNotify, type OsNotifyPayload } from "@/lib/osNotify";
import { isPushLive, type PushPayload } from "@/lib/webPush";
import { priceText } from "@/lib/platformCurrency";
import type { AccountPlatform } from "@/lib/platformTable";
import { isMoney, renderText } from "@/lib/notifText";
import { BRAND_NAME } from "@/lib/brand";
import { isChatId, lookTip, seeTip, tipCents, tipIdsOf, type TipEntry } from "@/lib/tipIdentity";
import {
  amountOf,
  appendNotifHistory,
  dispatchNotifArrived,
  historyIds,
  mapOfTypeToKey,
  type CachedNotification,
  type EventAmount,
  type NotifSettings,
  type NotifTypeKey,
} from "@/lib/notifSettings";

export const MAX_SEEN_IDS = 500;
// Bounded to MAX_SEEN_IDS per account; OF only re-pushes recent locale variants, so older ids can't recur.
const seenIdsByAccount = new Map<string, Set<string>>();

export function claimUnseen(aid: string, id: string): boolean {
  const seen = seenIdsByAccount.get(aid) ?? new Set<string>();
  if (seen.has(id)) return false;
  seen.add(id);
  while (seen.size > MAX_SEEN_IDS) {
    const oldest = seen.values().next().value;
    if (oldest === undefined) break;
    seen.delete(oldest);
  }
  seenIdsByAccount.set(aid, seen);
  return true;
}

export const claimAllUnseen = (a: Arrival): boolean =>
  idsOf(a).map((k) => claimUnseen(a.accountId, k)).every(Boolean);

export const idsOf = (a: Arrival): readonly string[] => a.ids ?? [a.id];

let tipEntries: TipEntry[] = [];
const heldTips = new Map<string, Arrival>();
const HELD_TIPS_MAX = 200;

const isTipOf = (a: Arrival) => a.typeKey === "tip" && a.user.id != null;

const linksChat = (a: Arrival): boolean | undefined => {
  const h = a.historyText ?? "";
  return h.includes("href=") ? /\/my\/chats\/chat\/(\d+)/.exec(h)?.[1] === String(a.user.id) : undefined;
};

export const absorbed = (a: Arrival) => !!a.ownIds && a.id !== a.ownIds[0];

const tipSeen = (a: Arrival, st?: number) =>
  ({ aid: a.accountId, fan: String(a.user.id), cents: a.cents ?? tipCents(a.text), at: st, ids: idsOf(a), chatLink: linksChat(a) });

export function readTip(a: Arrival, at?: number): Arrival {
  if (!isTipOf(a)) return a;
  const ids = lookTip(tipEntries, tipSeen(a, at), relayNow());
  return { ...a, id: ids[0], ids };
}

export function historyShown(c: CachedNotification, shown: (id: string) => boolean): boolean {
  const ids = historyIds(c);
  return ids.some(shown) || (c.typeKey === "tip" && !!tipIdsOf(tipEntries, c.accountId, ids)?.some(shown));
}

const tellPaired = () => { window.dispatchEvent(new CustomEvent("chatterly:notif-history", { detail: { money: true } })); };

export function oneTip(a: Arrival, st: number | undefined, onFreed?: (held: Arrival) => void): Arrival {
  if (!isTipOf(a)) return a;
  const aid = a.accountId;
  const r = seeTip(tipEntries, tipSeen(a, st), relayNow());
  tipEntries = r.entries;
  const out = { ...a, id: r.ids[0], ids: r.ids, ownIds: idsOf(a) };
  if (out.id !== a.id) {
    scheduleDeferredNotify(tellPaired);
    heldTips.set(`${aid}:${a.id}`, a);
    if (heldTips.size > HELD_TIPS_MAX) heldTips.delete(heldTips.keys().next().value as string);
  }
  if (r.freed) {
    seenIdsByAccount.get(aid)?.delete(r.freed);
    const held = r.ids.includes(r.freed) ? undefined : heldTips.get(`${aid}:${r.freed}`);
    heldTips.delete(`${aid}:${r.freed}`);
    if (held) onFreed?.({ ...held, ids: [r.freed] });
  }
  return out;
}

export interface Toast {
  id: string;
  accountId: string | null;
  typeKey: NotifTypeKey | null;
  rawType: string;
  user: NotificationUser | null;
  text: string;
  createdAt: number;
  bubble: boolean;
  href: string | null;
  expiresAt: number;
  action?: { label: string; run: () => void };
  msgNotif?: { creator: string; more: number };
  pop?: boolean;
}

export const TOAST_TTL_MS = 8_000;
export const MAX_TOASTS_VISIBLE = 6;

const toastListeners = new Set<() => void>();
const EMPTY_TOASTS: Toast[] = [];
let currentToasts: Toast[] = [];
let toastBatchDirty = false;
let toastBatchBound = false;

function publishNow() {
  for (const fn of toastListeners) fn();
}

function publish() {
  if (eventBus?.inBatch?.() && eventBus?.onBatchEnd) {
    if (!toastBatchBound) {
      toastBatchBound = true;
      eventBus.onBatchEnd(() => {
        if (!toastBatchDirty) return;
        toastBatchDirty = false;
        notifyManager.schedule(publishNow);
      });
    }
    toastBatchDirty = true;
    return;
  }
  scheduleStoreNotify(publishNow);
}

export function pushToast(t: Toast) {
  const dedupKey = `${t.accountId}:${t.id}`;
  if (currentToasts.some((x) => `${x.accountId}:${x.id}` === dedupKey)) return;
  const lane = currentToasts.filter((x) => !!x.pop === !!t.pop);
  const evicted = new Set(lane.slice(0, Math.max(0, lane.length + 1 - MAX_TOASTS_VISIBLE)));
  currentToasts = [...currentToasts.filter((x) => !evicted.has(x)), t];
  publish();
  const ttl = Math.max(0, t.expiresAt - Date.now());
  window.setTimeout(() => dismissToast(t.accountId, t.id), ttl);
}

export function dismissToast(accountId: string | null, id: string) {
  const before = currentToasts.length;
  currentToasts = currentToasts.filter((t) => !(t.accountId === accountId && t.id === id));
  if (currentToasts.length !== before) publish();
}

export function patchToastHref(accountId: string, id: string, href: string): void {
  const idx = currentToasts.findIndex((x) => x.accountId === accountId && x.id === id);
  if (idx < 0) return;
  if (currentToasts[idx].href === href) return;
  currentToasts = currentToasts.map((t, i) => (i === idx ? { ...t, href } : t));
  publish();
}

export function hasToast(accountId: string, id: string): boolean {
  return currentToasts.some((x) => x.accountId === accountId && x.id === id);
}

export function patchToast(accountId: string, id: string, patch: Partial<Omit<Toast, "accountId" | "id" | "expiresAt">>): void {
  const idx = currentToasts.findIndex((x) => x.accountId === accountId && x.id === id);
  if (idx < 0) return;
  currentToasts = currentToasts.map((t, i) => (i === idx ? { ...t, ...patch } : t));
  publish();
}

function subscribeToasts(cb: () => void): () => void {
  toastListeners.add(cb);
  return () => { toastListeners.delete(cb); };
}

const getToasts = (): Toast[] => currentToasts;
const getServerToasts = (): Toast[] => EMPTY_TOASTS;

export function useToastStack(): Toast[] {
  return useSyncExternalStore(subscribeToasts, getToasts, getServerToasts);
}

export function seedName(
  qc: QueryClient, accountId: string, id: FanId, u: { name?: string; username?: string; avatar?: string | null },
): void {
  mergeOFUserName(qc, accountId, id, (prev) => ({
    id,
    name: u.name || prev?.name,
    username: u.username || prev?.username,
    avatar: u.avatar || prev?.avatar || null,
    customNickname: prev?.customNickname ?? null,
  }));
}

export function knownFanUser(
  qc: QueryClient, accountId: string, fanId: FanId, user: NotificationUser,
): NotificationUser {
  const cached = qc.getQueryData<OFUserName | null>(ofUserNameKey(accountId, fanId));
  const row = findFanChatRow(qc, accountId, fanId)?.withUser;
  return {
    ...user,
    name: pickFanName([user, ...fanSources(row, cached ?? undefined)]),
    username: user.username || cached?.username || row?.username,
    avatar: user.avatar || cached?.avatar || row?.avatar || undefined,
  };
}

function withFanTab(href: string | null, name: string): string | null {
  if (!href) return href;
  const u = new URL(href, "http://link.invalid");
  u.searchParams.set(FAN_TAB_PARAM, name);
  return u.pathname + u.search;
}

export function namedArrival(qc: QueryClient, a: Arrival): Arrival {
  if (a.user.id == null) return a;
  const user = knownFanUser(qc, a.accountId, a.user.id, a.user);
  if (!user.name || user.name === a.user.name) return { ...a, user };
  return { ...a, user, href: withFanTab(a.href, user.name) };
}

export function nameLateToasts(qc: QueryClient): () => void {
  return qc.getQueryCache().subscribe((e) => {
    const key = e.type === "updated" ? parseOfUserNameKey(e.query.queryKey) : null;
    if (!key) return;
    const nameless = currentToasts.flatMap((t) =>
      !t.user?.name && t.user?.id != null && t.accountId === key.aid && sameUserId(t.user.id, key.fanId)
        ? [{ t, prior: t.user, id: t.user.id }] : []);
    if (!nameless.length) return;
    queueMicrotask(() => {
      for (const { t, prior, id } of nameless) {
        const user = knownFanUser(qc, key.aid, id, prior);
        if (user.name) patchToast(key.aid, t.id, { user, href: withFanTab(t.href, user.name) });
      }
    });
  });
}

export const MISS_TTL_MS = 60_000;
export const MISSED_USERNAME_MAX = 200;
const missedAt = new Map<string, number>();
const inflightLookups = new Map<string, Promise<FanId | null>>();

export function missedUsernameCount(): number {
  return missedAt.size;
}

function recordMiss(key: string, now: number): void {
  missedAt.delete(key);
  missedAt.set(key, now);
  if (missedAt.size <= MISSED_USERNAME_MAX) return;
  for (const [k, at] of missedAt) {
    if (now - at >= MISS_TTL_MS) missedAt.delete(k);
  }
  while (missedAt.size > MISSED_USERNAME_MAX) {
    const old = missedAt.keys().next().value;
    if (old === undefined) break;
    missedAt.delete(old);
  }
}

let lookupGen = 0;

registerIdentityReset(() => {
  lookupGen += 1;
  missedAt.clear();
  inflightLookups.clear();
});

export async function resolveUsernameId(
  accountId: string,
  username: string,
  qc: QueryClient,
): Promise<FanId | null> {
  const hit = findOFUserByUsername(qc, accountId, username);
  if (isValidFanId(hit?.id)) return hit.id;
  const key = `${accountId}:${username}`;
  if (Date.now() - (missedAt.get(key) ?? -Infinity) < MISS_TTL_MS) return null;
  const inflight = inflightLookups.get(key);
  if (inflight) return inflight;

  const gen = lookupGen;
  const p = (async () => {
    try {
      const u = await relay.get<{
        id?: number | string;
        name?: string;
        username?: string;
        avatar?: string | null;
      }>(
        `/api/of/v2/users/${encodeURIComponent(username)}`,
        { accountId },
      );
      if (gen !== lookupGen) return null;
      // Keep the id as sent: Number() truncated a Fansly snowflake and keyed the cache off an id nothing else looks up.
      const id = u?.id;
      if (!isValidFanId(id)) {
        recordMiss(key, Date.now());
        return null;
      }
      seedName(qc, accountId, id, { ...u, username: u.username || username });
      return id;
    } catch {
      if (gen === lookupGen) recordMiss(key, Date.now());
      return null;
    } finally {
      if (gen === lookupGen) inflightLookups.delete(key);
    }
  })();
  inflightLookups.set(key, p);
  return p;
}

export interface Arrival extends EventAmount {
  id: string;
  accountId: string;
  typeKey: NotifTypeKey | null;
  rawType: string;
  user: NotificationUser;
  text: string;
  historyText?: string;
  replacePairs?: Record<string, string>;
  createdMs: number;
  href: string | null;
  ids?: readonly string[];
  ownIds?: readonly string[];
  newSubscriber?: boolean;
  pushedAt?: number;
}

export function deliverDecision(settings: NotifSettings, n: Arrival, now = Date.now()): Toast | null {
  if (!settings.enabled || (n.typeKey && !settings.toast[n.typeKey])) return null;
  return {
    id: n.id,
    accountId: n.accountId,
    typeKey: n.typeKey,
    rawType: n.rawType,
    user: n.user,
    text: n.text,
    createdAt: n.createdMs,
    bubble: n.typeKey ? !!settings.bubble[n.typeKey] : false,
    href: n.href,
    expiresAt: now + TOAST_TTL_MS,
  };
}

// History is mirrored ALWAYS, even for muted arrivals; muting popups must not blind the bell and money rail. A push-notice never mirrors (thin copy would dedupe away the full row).
export function mirrorNotification(n: Arrival): void {
  const [id, ...alsoIds] = n.ownIds ?? [n.id, ...idsOf(n).filter((k) => k !== n.id)];
  appendNotifHistory({
    id,
    ...(alsoIds.length ? { alsoIds } : {}),
    accountId: n.accountId,
    type: n.rawType,
    typeKey: n.typeKey,
    user: {
      id: n.user.id,
      name: n.user.name,
      username: n.user.username,
      avatar: n.user.avatar,
    },
    text: n.historyText ?? n.text,
    replacePairs: n.replacePairs,
    ...amountOf(n),
    createdAt: new Date(n.createdMs).toISOString(),
  });
}

export function pingNotification(settings: NotifSettings, n: Arrival): boolean {
  const toast = deliverDecision(settings, n);
  if (!toast) return false;

  dispatchNotifArrived(n.typeKey, n.accountId);
  pushToast(toast);
  pingOsNotification(settings, n);
  return true;
}

export function pingOsNotification(settings: NotifSettings, n: Arrival): void {
  // OS ping only while unfocused; with a live Web Push subscription the relay/service worker pings, so the page never does.
  const focused = typeof document !== "undefined" ? document.hasFocus() : true;
  if (settings.osPing && !focused && !isPushLive()) void osNotify(noticeOf(n));
}

export function noticeOf(n: Arrival): OsNotifyPayload {
  return {
    id: `${n.accountId}:${n.id}`,
    title: n.user.name || n.user.username || BRAND_NAME,
    body: n.text || n.rawType || "New activity",
    href: n.href,
  };
}

export function extractAvatarFromHtml(raw: string | undefined | null): string | null {
  if (!raw || typeof raw !== "string") return null;
  const m = raw.match(/<img[^>]*\bsrc=["']([^"']+)["']/i);
  return m ? m[1] : null;
}

// OF's toast `user` is the recipient (the model), not the actor; the actor's avatar is the first <img> in the HTML `text`.
export function extractUsernameFromHtml(raw: string | undefined | null): string | null {
  if (!raw || typeof raw !== "string") return null;
  const m = raw.match(/href=["']https?:\/\/(?:www\.)?onlyfans\.com\/([A-Za-z0-9._-]+)["']/i);
  return m ? m[1] : null;
}

export function arrivedMs(createdAt: unknown, now: number): number {
  return typeof createdAt === "string" && createdAt ? Date.parse(toUtcIso(createdAt)) || now : now;
}

const asFanId = (v: unknown): FanId | undefined =>
  typeof v === "number" ? (isValidFanId(v) ? v : undefined) : typeof v === "string" ? fanIdFromParam(v) ?? undefined : undefined;

const NEW_SUBSCRIBER_CODES: readonly unknown[] = ["new_subscriber", "new_subscriber_trial"];

export function toastArrival(aid: string, raw: unknown, now = relayNow()): Arrival | null {
  if (!raw || typeof raw !== "object") return null;
  const t = raw as Record<string, unknown>;
  if (t.id == null) return null;
  const id = String(t.id);

  const typeKey = mapOfTypeToKey(typeof t.type === "string" ? t.type : null);

  const rawText = (typeof t.text === "string" ? t.text : "")
    || (typeof t.description === "string" ? t.description : "")
    || (typeof t.title === "string" ? t.title : "");
  const data = (t.data && typeof t.data === "object")
    ? (t.data as { relatedUser?: Record<string, unknown>; replacements?: Record<string, string> })
    : undefined;
  const relatedUser = data?.relatedUser;
  const repl = data?.replacements;
  const fromReplId = repl?.["{RELATED_USER_ID}"];
  const fromReplName = repl?.["{RELATED_USER_NAME}"];
  const fromReplLogin = repl?.["{RELATED_USER_LOGIN}"];
  const fromReplAvatar = repl?.["{RELATED_USER_AVATAR}"];

  const fromUser = (t.fromUser as NotificationUser | undefined);
  const recipientUser = (t.user as NotificationUser | undefined);
  const htmlAvatar = extractAvatarFromHtml(rawText);
  const htmlUsername = extractUsernameFromHtml(rawText);

  const relatedAvatarObj = relatedUser?.avatarThumbs as
    | { c50?: string; c144?: string }
    | undefined;
  const relatedAvatar =
    relatedAvatarObj?.c144 ||
    relatedAvatarObj?.c50 ||
    (typeof relatedUser?.avatar === "string" ? relatedUser.avatar : undefined);

  const relatedId = asFanId(relatedUser?.id) ?? asFanId(fromReplId);

  const user: NotificationUser = {
    id: relatedId ?? asFanId(fromUser?.id),
    name:
      (typeof relatedUser?.name === "string" ? relatedUser.name : undefined) ||
      fromReplName ||
      fromUser?.name ||
      recipientUser?.name,
    username:
      (typeof relatedUser?.username === "string" ? relatedUser.username : undefined) ||
      fromReplLogin ||
      fromUser?.username ||
      htmlUsername ||
      recipientUser?.username,
    avatar:
      relatedAvatar ||
      fromReplAvatar ||
      fromUser?.avatar ||
      htmlAvatar ||
      undefined,
  };

  const replacePairs = repl ?? (t.replacePairs as Record<string, string> | undefined);
  const mid = typeKey === "tip" && typeof t.messageId === "number" ? chatMessageNotifId(t.messageId) : null;
  return {
    id: mid ?? id,
    ...(mid ? { ids: [mid, id] } : {}),
    accountId: aid,
    typeKey,
    rawType: typeof t.type === "string" ? t.type : "",
    user,
    text: renderText(rawText, replacePairs),
    historyText: rawText,
    replacePairs,
    createdMs: arrivedMs(t.createdAt, now),
    href: notificationHref(aid, user, { refresh: isMoney(typeKey) }),
    newSubscriber: typeKey === "subscribed" && NEW_SUBSCRIBER_CODES.includes(t.subType),
  };
}

export const chatMessageNotifId = (messageId: string | number) => `m${messageId}`;

type DmSource = Pick<ChatTarget, "accountId" | "fanId" | "fromId"> & { msg: Omit<ChatTarget["msg"], "id"> & { id: number | string } };

export function dmArrival(target: DmSource, platform: AccountPlatform, now = Date.now()): Arrival {
  const { accountId: aid, fanId, msg, fromId } = target;
  const fromUser = msg.fromUser;
  const user = {
    id: fromId,
    name: fromUser?.name,
    username: fromUser?.username,
    displayName: fromUser?.displayName,
    avatar: fromUser?.avatar,
  };
  const rawText = (typeof msg.text === "string" ? msg.text : "").trim();
  const tip = !!msg.isTip;
  const cents = tip ? Math.round((Number(msg.tipAmount) || Number(msg.price) || 0) * 100) : 0;
  const text = tip
    ? (cents > 0 ? `Tipped you ${priceText(platform, cents, msg)}` : "Sent you a tip")
    : renderText(rawText) || ((msg.mediaCount ?? 0) > 0 ? "Sent you media" : "Sent you a message");
  return {
    id: chatMessageNotifId(msg.id),
    accountId: aid,
    typeKey: tip ? "tip" : "message",
    rawType: tip ? "tip" : "message",
    user,
    text,
    historyText: tip ? text : rawText || text,
    ...(cents > 0 && amountOf({ cents, currency: msg.currency })),
    createdMs: arrivedMs(msg.createdAt, now),
    href: notificationHref(aid, { ...user, id: fanId }, { refresh: tip }),
  };
}

export interface ChatBump {
  accountId: string;
  fanId: FanId;
  messageId: string;
  createdAt?: string;
  isTip: boolean;
}

export function chatBump(env: { __account_id?: unknown; chat_bumped?: unknown }): ChatBump | null {
  const b = env.chat_bumped as { fan_id?: unknown; message_id?: unknown; created_at?: unknown; is_tip?: unknown } | undefined;
  const aid = env.__account_id;
  const fanId = typeof b?.fan_id === "string" ? fanIdFromParam(b.fan_id) : null;
  if (typeof aid !== "string" || !aid || fanId == null || typeof b?.message_id !== "string" || !b.message_id) return null;
  return {
    accountId: aid, fanId, messageId: b.message_id,
    createdAt: typeof b.created_at === "string" ? b.created_at : undefined, isTip: b.is_tip === true,
  };
}

export interface PurchaseNotified {
  notif_id: string;
  fan_id: FanId;
  amount_cents?: number;
  created_at?: string | null;
  name?: string | null;
  displayName?: string | null;
  source?: "live" | "poll";
  tier?: "fast" | "slow";
}

// The id is OF's own, unprefixed: it MUST equal the feed's id for this purchase or rail/bell dedupe fails.
export function purchaseArrival(
  aid: string, p: PurchaseNotified, platform: AccountPlatform, now = relayNow(),
): Arrival {
  const user = { id: p.fan_id, name: p.name || undefined, displayName: p.displayName };
  const cents = Number(p.amount_cents);
  const known = Number.isFinite(cents) && cents > 0;
  return {
    id: String(p.notif_id),
    accountId: aid,
    typeKey: "purchases",
    rawType: "purchases",
    user,
    text: known ? `Unlocked your PPV — ${priceText(platform, cents)}` : "Unlocked your PPV",
    ...(known && amountOf({ cents })),
    createdMs: arrivedMs(p.created_at, now),
    href: notificationHref(aid, user, { refresh: true }),
  };
}

export function pushArrival(raw: unknown, now = relayNow()): Arrival | null {
  if (!raw || typeof raw !== "object") return null;
  const p = raw as PushPayload;
  const aid = p.account_id == null ? "" : String(p.account_id);
  const tag = typeof p.tag === "string" ? p.tag : "";
  if (!aid || !tag.startsWith(`${aid}:`) || tag.length <= aid.length + 1) return null;
  const href = typeof p.href === "string" && p.href.startsWith("/") && !p.href.startsWith("//") ? p.href : null;
  const rawType = typeof p.type === "string" ? p.type : "";
  const title = typeof p.title === "string" && p.title !== BRAND_NAME ? p.title : undefined;
  const at = typeof p.at === "number" && Number.isFinite(p.at) ? p.at : undefined;
  return {
    id: tag.slice(aid.length + 1),
    accountId: aid,
    typeKey: mapOfTypeToKey(rawType),
    rawType,
    user: { id: (href && fanTabOf(href)?.fanId) || undefined, name: title },
    text: typeof p.body === "string" ? p.body : "",
    createdMs: now,
    href,
    ...(at === undefined ? {} : { pushedAt: at }),
    ...(p.sub === 1 && mapOfTypeToKey(rawType) === "subscribed" ? { newSubscriber: true } : {}),
  };
}

// No `at` (a relay before it sent one): the push may be hours old, so it stays silent. Read-only like every push: the id is the stream's.
export function pushedCard(a: Arrival): Arrival | null {
  const at = a.pushedAt;
  if (at === undefined || (a.typeKey === "tip" && !isChatId(a.id))) return null;
  return { ...a, id: idsOf(a)[0], createdMs: at };
}

export function deliverPushNotice(
  raw: unknown, settingsFor: (aid: string) => NotifSettings,
  takes: (arrival: Arrival) => boolean,
  allows: (arrival: Arrival) => Verdict = () => true,
  claimed: (arrival: Arrival, toasted: boolean) => void = () => {},
): boolean {
  const pushed = pushArrival(raw);
  if (!pushed || !takes(pushed)) return false;
  const a = isTipOf(pushed) ? { ...readTip(pushed, pushed.pushedAt), id: pushed.id } : pushed;
  const settings = settingsFor(a.accountId);
  whenAllowed(allows(a), () => { if (claimAllUnseen(a)) claimed(a, pingNotification(settings, a)); });
  return true;
}
