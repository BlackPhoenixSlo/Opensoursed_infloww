"use client";


import { isAlertSoundId, type AlertSoundId } from "./alertSounds";
import { parseJSON } from "./persist";
import { createStoredValue, readStored } from "./storageSync";
import { registerIdentityReset } from "@/lib/identityReset";
import { scheduleDeferredNotify } from "@/lib/frameNotify";
import type { FanId } from "@/lib/fanId";
import type { Platform } from "@/lib/platform";
import { accountPlatform, isPlatform, PLATFORMS } from "@/lib/platformTable";
import type { AccountMeta } from "@/lib/relay";

export type NotifTypeKey =
  | "message"
  | "purchases"
  | "tip"
  | "subscribed"
  | "commented"
  | "mentioned"
  | "favorited";

export const NOTIF_TYPES: { key: NotifTypeKey; label: string; icon: string }[] = [
  { key: "message",    label: "Messages",     icon: "💬" },
  { key: "purchases",  label: "Purchases",    icon: "💰" },
  { key: "tip",        label: "Tips",         icon: "💸" },
  { key: "subscribed", label: "Subscribers",  icon: "⭐" },
  { key: "mentioned",  label: "Mentions",     icon: "@" },
  { key: "commented",  label: "Comments",     icon: "💭" },
  { key: "favorited",  label: "Likes",        icon: "♡" },
];

export const PRO_KEYS = ["message", "purchases", "tip", "subscribed"] as const;
export type ProKey = (typeof PRO_KEYS)[number];
const isProKey = (k: NotifTypeKey | null): k is ProKey => (PRO_KEYS as readonly string[]).includes(k ?? "");

export interface NotifSettings {
  enabled: boolean;
  toast: Record<NotifTypeKey, boolean>;
  bubble: Record<NotifTypeKey, boolean>;
  pro: Record<ProKey, boolean>;
  osPing: boolean;
  platforms: Record<Platform, boolean>;
  sounds: Record<AlertKind, SoundPref>;
}

export type AlertKind = "sale" | "reminder";

export interface SoundPref {
  on: boolean;
  sound: AlertSoundId;
}

export const ALERT_KINDS: { key: AlertKind; label: string }[] = [
  { key: "sale", label: "New PPV sale or tip" },
  { key: "reminder", label: "Timed reminder" },
];

export const DEFAULT_NOTIF_SETTINGS: NotifSettings = {
  enabled: true,
  toast: {
    message: false,
    purchases: true,
    tip: true,
    subscribed: false,
    mentioned: false,
    commented: false,
    favorited: false,
  },
  bubble: {
    message: false,
    purchases: true,
    tip: true,
    subscribed: false,
    mentioned: false,
    commented: false,
    favorited: false,
  },
  pro: { message: false, purchases: true, tip: true, subscribed: false },
  osPing: true,
  platforms: Object.fromEntries(PLATFORMS.map((p) => [p.key, true])) as Record<Platform, boolean>,
  sounds: {
    sale: { on: true, sound: "s1" },
    reminder: { on: true, sound: "s1" },
  },
};

function readSoundPref(raw: unknown, def: SoundPref): SoundPref {
  const p = (raw && typeof raw === "object" ? raw : {}) as Partial<SoundPref>;
  return {
    on: typeof p.on === "boolean" ? p.on : def.on,
    sound: isAlertSoundId(p.sound) ? p.sound : def.sound,
  };
}

export function proOn(s: Pick<NotifSettings, "pro">, key: NotifTypeKey | null): boolean {
  return !isProKey(key) || s.pro[key];
}

export function platformOn(s: Pick<NotifSettings, "platforms">, account: Pick<AccountMeta, "platform"> | undefined): boolean {
  const p = accountPlatform(account ?? {});
  return isPlatform(p) && s.platforms[p];
}

const STORAGE_KEY = "chatterly:notif-settings:v1";

const DEFAULTS_ROUND = 4;
const CORE_KEYS: NotifTypeKey[] = ["message", "purchases", "tip", "subscribed"];
const coreDefaults = (d: Record<NotifTypeKey, boolean>) => Object.fromEntries(CORE_KEYS.map((k) => [k, d[k]]));

type SavedNotifSettings = Omit<Partial<NotifSettings>, "sounds"> & {
  defaultsRound?: number;
  sounds?: Partial<NotifSettings["sounds"]> & { message?: unknown };
};

function decodeNotifSettings(raw: string | null): NotifSettings {
  const parsed = parseJSON<SavedNotifSettings>(raw);
  if (!parsed) return DEFAULT_NOTIF_SETTINGS;
  const round = parsed.defaultsRound ?? 1;
  const stale = round < 3;
  const sale = readSoundPref(parsed.sounds?.sale ?? parsed.sounds?.message, DEFAULT_NOTIF_SETTINGS.sounds.sale);
  return {
    enabled: round < 2 ? true : (parsed.enabled ?? DEFAULT_NOTIF_SETTINGS.enabled),
    toast: { ...DEFAULT_NOTIF_SETTINGS.toast, ...(parsed.toast ?? {}), ...(stale ? coreDefaults(DEFAULT_NOTIF_SETTINGS.toast) : {}) },
    bubble: { ...DEFAULT_NOTIF_SETTINGS.bubble, ...(parsed.bubble ?? {}), ...(stale ? coreDefaults(DEFAULT_NOTIF_SETTINGS.bubble) : {}) },
    pro: { ...DEFAULT_NOTIF_SETTINGS.pro, ...(parsed.pro ?? {}) },
    osPing: parsed.osPing ?? DEFAULT_NOTIF_SETTINGS.osPing,
    platforms: { ...DEFAULT_NOTIF_SETTINGS.platforms, ...(parsed.platforms ?? {}) },
    sounds: {
      sale: round < 4 ? { ...sale, on: true } : sale,
      reminder: readSoundPref(parsed.sounds?.reminder, DEFAULT_NOTIF_SETTINGS.sounds.reminder),
    },
  };
}

export const readFreshNotifSettings = () => decodeNotifSettings(readStored(STORAGE_KEY));

export const { read: readNotifSettings, set: writeNotifSettings, use: useStoredNotifSettings } = createStoredValue<NotifSettings>(
  STORAGE_KEY, "chatterly:notif-settings", DEFAULT_NOTIF_SETTINGS, decodeNotifSettings,
  (s) => JSON.stringify({ ...s, defaultsRound: DEFAULTS_ROUND }),
);

export const ALL_FILTER = "all";
export type FilterId = NotifTypeKey | typeof ALL_FILTER;

const FILTER_KEYS = {
  topbar: "chatterly:notif-filter:v1",
  pro: "chatterly:notif-filter-pro:v1",
};
type FilterVariant = keyof typeof FILTER_KEYS;

export function readNotifFilterId(variant: FilterVariant): string | null {
  if (typeof window === "undefined") return null;
  try { return window.localStorage.getItem(FILTER_KEYS[variant]); } catch { return null; }
}

export function writeNotifFilterId(id: FilterId, variant: FilterVariant): void {
  try { window.localStorage.setItem(FILTER_KEYS[variant], id); } catch { }
}

export function mapOfTypeToKey(rawType: string | undefined | null): NotifTypeKey | null {
  if (!rawType) return null;
  const t = rawType.toLowerCase();
  if (t === "message" || t === "messages" || t === "chatmessage") return "message";
  if (t === "tip" || t === "tips") return "tip";
  if (t === "purchase" || t === "purchases" || t === "paided_message" || t === "paided_post") return "purchases";
  if (t === "subscribed" || t === "subscriber" || t === "subscription") return "subscribed";
  if (t === "commented" || t === "comment") return "commented";
  if (t === "mentioned" || t === "mention") return "mentioned";
  if (t === "favorited" || t === "favorite" || t === "like" || t === "liked") return "favorited";
  return null;
}


export interface EventAmount {
  cents?: number;
  currency?: string | null;
}

export const amountOf = (n: EventAmount): EventAmount => ({
  ...(n.cents != null && { cents: n.cents }),
  ...(n.currency && { currency: n.currency }),
});

export interface CachedNotification extends EventAmount {
  id: string;
  alsoIds?: readonly string[];
  accountId: string;
  type: string;
  typeKey: NotifTypeKey | null;
  user: {
    id?: FanId;
    name?: string;
    username?: string;
    avatar?: string;
  };
  text: string;
  replacePairs?: Record<string, string>;
  createdAt: string;
  respondedBy?: string;
}

// OF's /users/notifications omits likes (measured: [] with favorited=51); SSE toasts carry them, so recent ones are kept here.
// Memory only: owner accepts losing it on reload (live feeds refill it).
const LEGACY_KEYS = ["chatterly:notif-history:v1", "chatterly:notif-responded:v1"];
const HISTORY_MAX_PER_ACCOUNT = 100;
const RESPONDED_MAX_PER_ACCOUNT = 500;
const HISTORY_TTL_MS = 7 * 24 * 60 * 60 * 1000;

type HistoryMap = Record<string, CachedNotification[]>;
export interface FanResponse { by: string; at: number }
type RespondedMap = Record<string, Record<string, FanResponse>>;

const history = new Map<string, CachedNotification[]>();
const responded = new Map<string, Map<string, FanResponse>>();

export function clearNotifHistory(): void {
  history.clear();
  responded.clear();
}
registerIdentityReset(clearNotifHistory);

if (typeof window !== "undefined") {
  try { for (const k of LEGACY_KEYS) window.localStorage.removeItem(k); } catch { }
}

const tsOf = (n: CachedNotification) => Date.parse(n.createdAt);

function trimExpired(list: CachedNotification[], cutoff: number): CachedNotification[] {
  let end = list.length;
  while (end > 0 && !(tsOf(list[end - 1]) >= cutoff)) end--;
  return end === list.length ? list : list.slice(0, end);
}

export function readNotifHistory(): HistoryMap {
  const cutoff = Date.now() - HISTORY_TTL_MS;
  const out: HistoryMap = {};
  for (const [aid, list] of history) out[aid] = trimExpired(list, cutoff).slice();
  return out;
}

let historyChangeQueued = false;
let historyChangeMoney = false;

const isMoneyHistoryType = (typeKey: NotifTypeKey | null | undefined): boolean =>
  typeKey === "tip" || typeKey === "purchases";

function notifyNotifHistoryChanged(money: boolean): void {
  if (money) historyChangeMoney = true;
  if (historyChangeQueued) return;
  try {
    scheduleDeferredNotify(() => {
      const hadMoney = historyChangeMoney;
      historyChangeQueued = false;
      historyChangeMoney = false;
      try { window.dispatchEvent(new CustomEvent("chatterly:notif-history", { detail: { money: hadMoney } })); } catch { }
    });
    historyChangeQueued = true;
  } catch { }
}

export const historyIds = (c: CachedNotification): readonly string[] => [c.id, ...(c.alsoIds ?? [])];

export function appendNotifHistory(n: CachedNotification): void {
  if (typeof window === "undefined") return;
  const ts = tsOf(n);
  const cutoff = Date.now() - HISTORY_TTL_MS;
  if (!(ts >= cutoff)) return;
  const raw = history.get(n.accountId) ?? [];
  const list = trimExpired(raw, cutoff);
  let droppedMoney = list.length < raw.length
    && raw.slice(list.length).some((x) => isMoneyHistoryType(x.typeKey));
  const nIds = historyIds(n);
  const j = list.findIndex((x) => historyIds(x).some((id) => nIds.includes(id)));
  const money = isMoneyHistoryType(n.typeKey);
  if (j >= 0) {
    const alsoIds = [...new Set([...(list[j].alsoIds ?? []), ...nIds])].filter((id) => id !== list[j].id);
    if (alsoIds.length === (list[j].alsoIds?.length ?? 0)) {
      if (droppedMoney) {
        history.set(n.accountId, list);
        notifyNotifHistoryChanged(true);
      }
      return;
    }
    history.set(n.accountId, list.map((x, k) => (k === j ? { ...x, alsoIds } : x)));
    notifyNotifHistoryChanged(money || droppedMoney || isMoneyHistoryType(list[j].typeKey));
    return;
  }
  let i = 0;
  while (i < list.length && tsOf(list[i]) >= ts) i++;
  const next = [...list.slice(0, i), n, ...list.slice(i)];
  if (next.length > HISTORY_MAX_PER_ACCOUNT) {
    if (next.slice(HISTORY_MAX_PER_ACCOUNT).some((x) => isMoneyHistoryType(x.typeKey))) droppedMoney = true;
    history.set(n.accountId, next.slice(0, HISTORY_MAX_PER_ACCOUNT));
  } else {
    history.set(n.accountId, next);
  }
  notifyNotifHistoryChanged(money || droppedMoney);
}

export function patchNotifHistoryUser(
  accountId: string,
  notifId: string,
  patch: Partial<CachedNotification["user"]>,
): void {
  if (typeof window === "undefined") return;
  const list = history.get(accountId);
  const i = list?.findIndex((n) => n.id === notifId) ?? -1;
  if (!list || i < 0) return;
  list[i] = { ...list[i], user: { ...list[i].user, ...patch } };
  notifyNotifHistoryChanged(isMoneyHistoryType(list[i].typeKey));
}

export function readNotifResponded(): RespondedMap {
  const out: RespondedMap = {};
  for (const [aid, fans] of responded) out[aid] = Object.fromEntries(fans);
  return out;
}

export function respondedAfter(map: RespondedMap, accountId: string, fanId: FanId | undefined, ts: number): string | undefined {
  if (fanId == null) return undefined;
  const r = map[accountId]?.[String(fanId)];
  return r && r.at >= ts ? r.by : undefined;
}

export function markNotifHistoryResponded(accountId: string, fanId: FanId, by: string, at = Date.now()): void {
  if (typeof window === "undefined") return;
  const cutoff = Date.now() - HISTORY_TTL_MS;
  let fans = responded.get(accountId);
  if (!fans) responded.set(accountId, (fans = new Map()));
  const key = String(fanId);
  fans.delete(key);
  fans.set(key, { by, at });
  for (const [k, r] of fans) {
    if (k === key) break;
    if (fans.size > RESPONDED_MAX_PER_ACCOUNT || r.at < cutoff) fans.delete(k);
    else break;
  }
  const list = history.get(accountId);
  if (list) {
    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      if (n.respondedBy !== undefined || String(n.user.id) !== key || (Date.parse(n.createdAt) || 0) > at) continue;
      list[i] = { ...n, respondedBy: by };
    }
  }
  notifyNotifHistoryChanged(true);
}


export const NOTIF_ARRIVED_EVENT = "chatterly:notif-arrived";
export const NOTIF_CLEARED_EVENT = "chatterly:notif-cleared";

export interface NotifArrivedDetail { typeKey: NotifTypeKey | null; accountId: string }

export function dispatchNotifArrived(typeKey: NotifTypeKey | null, accountId: string): void {
  if (typeof window === "undefined") return;
  try { window.dispatchEvent(new CustomEvent<NotifArrivedDetail>(NOTIF_ARRIVED_EVENT, { detail: { typeKey, accountId } })); } catch { }
}

export function dispatchNotifCleared(): void {
  if (typeof window === "undefined") return;
  try { window.dispatchEvent(new CustomEvent(NOTIF_CLEARED_EVENT)); } catch { }
}
