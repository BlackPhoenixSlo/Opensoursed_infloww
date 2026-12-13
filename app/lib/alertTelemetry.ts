import { relayNow, relayOffsetKnown } from "@/lib/ageClock";
import { alertInScope, isCardAlert, type AlertArrival, type AlertCtx, type Verdict } from "@/lib/moneyAlertGate";
import { SETTINGS_EVENT as RAIL_SETTINGS_EVENT } from "@/lib/moneyRailStorage";
import { readNotifSettings } from "@/lib/notifSettings";
import { perfLog, perfOpId } from "@/lib/perfLog";
import { toUtcIso } from "@/lib/threadCache";
import { isPushLive, onPushState } from "@/lib/webPush";

export type RailWhy = "off" | "scope" | "inbox";

export interface PurchaseSeen {
  accountId: string;
  announceMs?: number;
  ageMs?: number;
  tier?: "fast" | "slow";
  source: "live" | "poll";
  idlePaused: boolean;
  focused: boolean;
  skewKnown: boolean;
}

export interface PurchaseWire {
  created_at?: string | null;
  source?: unknown;
  tier?: unknown;
}

const told = new Set<string>();
const noted = new Map<string, RailWhy | null>();
const waiting = new Map<string, PurchaseSeen>();

const hasFocus = () => typeof document === "undefined" || document.hasFocus();

export function purchaseSeen(aid: string, p: PurchaseWire, st: number | undefined, idlePaused: boolean): PurchaseSeen {
  const now = relayNow();
  const created = typeof p.created_at === "string" && p.created_at ? Date.parse(toUtcIso(p.created_at)) : NaN;
  return {
    accountId: aid,
    ...(st !== undefined ? { announceMs: Math.round(now - st) } : {}),
    ...(Number.isFinite(created) ? { ageMs: Math.round(now - created) } : {}),
    ...(p.tier === "fast" || p.tier === "slow" ? { tier: p.tier } : {}),
    source: p.source === "live" ? "live" : "poll",
    idlePaused,
    focused: hasFocus(),
    skewKnown: relayOffsetKnown(),
  };
}

export function gateWhy(ctx: AlertCtx, a: AlertArrival): Exclude<RailWhy, "off"> {
  return alertInScope(ctx, a.aid, isCardAlert(a.money, a.newSubscriber, a.fanId)) ? "inbox" : "scope";
}

export function whenDenied(v: Verdict, then: () => void): void {
  if (v === false) then();
  else if (v !== true) void v.then((ok) => { if (!ok) then(); }, () => undefined);
}

export function purchaseShown(id: string, seen: PurchaseSeen, why?: RailWhy): void {
  const key = `${seen.accountId}:${id}`;
  if (told.has(key)) return;
  told.add(key);
  noted.delete(key);
  waiting.delete(key);
  try {
    perfLog(perfOpId("purchase.toast"), "purchase.toast", "done",
      why ? { ...seen, outcome: "rail", why } : { ...seen, outcome: "toast" });
  } catch { }
}

const PENDING_MAX = 500;

function hold<V>(m: Map<string, V>, key: string, v: V): void {
  m.delete(key);
  m.set(key, v);
  if (m.size > PENDING_MAX) m.delete(m.keys().next().value as string);
}

export function noteAlert(aid: string, id: string, why?: RailWhy): void {
  const key = `${aid}:${id}`;
  if (told.has(key) || noted.get(key) === null) return;
  const seen = waiting.get(key);
  if (seen) purchaseShown(id, seen, why);
  else hold(noted, key, why ?? null);
}

export function purchaseShownAsNoted(id: string, seen: PurchaseSeen, fallback?: RailWhy): void {
  const key = `${seen.accountId}:${id}`;
  if (told.has(key)) return;
  const why = noted.get(key);
  if (why !== undefined) purchaseShown(id, seen, why ?? undefined);
  else if (fallback) purchaseShown(id, seen, fallback);
  else hold(waiting, key, seen);
}

export const TAB_ALERTS_GAP_MS = 60_000;
const SETTINGS_EVENTS = ["chatterly:notif-settings", RAIL_SETTINGS_EVENT, "chatterly-msg-notif-change", "storage"];

export interface TabAlertsSource {
  rail: () => boolean;
  msgNotif: () => boolean;
}

function perm(): NotificationPermission | "unsupported" {
  return typeof Notification === "undefined" ? "unsupported" : Notification.permission;
}

function tabAlerts(src: TabAlertsSource): Record<string, unknown> {
  const s = readNotifSettings();
  return {
    enabled: s.enabled, toastBuy: s.toast.purchases, toastTip: s.toast.tip, saleSound: s.sounds.sale.on, osPing: s.osPing,
    perm: perm(), push: isPushLive(), rail: src.rail(), msgNotif: src.msgNotif(),
  };
}

let tabSent: string | null = null;
let tabSentAt = -Infinity;

function afterPaint(cb: () => void): () => void {
  let t: ReturnType<typeof setTimeout> | undefined;
  const next = () => { t = setTimeout(cb, 0); };
  const raf = typeof requestAnimationFrame === "function" ? requestAnimationFrame(next) : (next(), undefined);
  return () => {
    if (raf !== undefined && typeof cancelAnimationFrame === "function") cancelAnimationFrame(raf);
    clearTimeout(t);
  };
}

export function watchTabAlerts(src: TabAlertsSource): () => void {
  if (typeof window === "undefined") return () => {};
  let timer: ReturnType<typeof setTimeout> | undefined;
  const send = () => {
    timer = undefined;
    try {
      const meta = tabAlerts(src);
      const key = JSON.stringify(meta);
      if (key === tabSent) return;
      tabSent = key;
      tabSentAt = Date.now();
      perfLog(perfOpId("tab.alerts"), "tab.alerts", "done", meta);
    } catch { }
  };
  const changed = () => {
    if (tabSent === null || timer !== undefined) return;
    timer = setTimeout(send, Math.max(0, tabSentAt + TAB_ALERTS_GAP_MS - Date.now()));
  };
  const cancelPaint = tabSent === null ? afterPaint(send) : () => {};
  for (const e of SETTINGS_EVENTS) window.addEventListener(e, changed);
  const offPush = onPushState(changed);
  return () => {
    cancelPaint();
    clearTimeout(timer);
    offPush();
    for (const e of SETTINGS_EVENTS) window.removeEventListener(e, changed);
  };
}
