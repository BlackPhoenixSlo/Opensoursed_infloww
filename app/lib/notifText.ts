import type { NotificationItem } from "@/lib/moneyRailStorage";
import type { NotifTypeKey } from "@/lib/notifSettings";
import { relayNow } from "@/lib/ageClock";

export const NOTIF_PAGE_SIZE = 20;

export function notifPath(type: string | null, offset = 0): string {
  const q = new URLSearchParams({ limit: String(NOTIF_PAGE_SIZE), offset: String(offset) });
  if (type) q.set("type", type);
  return `/api/of/v2/users/notifications?${q.toString()}`;
}

export function parseList(raw: unknown): NotificationItem[] {
  if (Array.isArray(raw)) return raw as NotificationItem[];
  if (raw && typeof raw === "object" && Array.isArray((raw as { list?: unknown }).list)) {
    return (raw as { list: NotificationItem[] }).list;
  }
  return [];
}

export const MONEY_TYPES = ["purchases", "tip"] as const;
export type MoneyTypeKey = (typeof MONEY_TYPES)[number];

export function isMoney(typeKey: NotifTypeKey | null | undefined): typeKey is MoneyTypeKey {
  return typeKey === "tip" || typeKey === "purchases";
}

export const MONEY_ROWS_CAP = 50;

export function moneyListKey(aid: string, typeKey: NotifTypeKey | null) {
  return isMoney(typeKey) ? ["notif-list", aid, typeKey] as const : null;
}

function replaceNotifPairs(raw: string, replacePairs?: Record<string, string>): string {
  let text = raw;
  if (replacePairs) {
    for (const [key, value] of Object.entries(replacePairs)) text = text.split(key).join(value);
  }
  return text;
}

export function renderText(raw: string, replacePairs?: Record<string, string>, tagSep = " "): string {
  return replaceNotifPairs(raw, replacePairs).replace(/<[^>]+>/g, tagSep).replace(/\s+/g, " ").trim();
}

export interface NotifTextPart { text: string; link: boolean }

export function notifTextParts(raw: string, replacePairs?: Record<string, string>): NotifTextPart[] {
  const s = replaceNotifPairs(raw, replacePairs);
  const parts: NotifTextPart[] = [];
  const push = (html: string, link: boolean) => {
    const text = html.replace(/<[^>]+>/g, "").replace(/\s+/g, " ");
    if (text) parts.push({ text, link });
  };
  const anchor = /<a\b[^>]*>([\s\S]*?)<\/a>/gi;
  let last = 0;
  for (const m of s.matchAll(anchor)) {
    push(s.slice(last, m.index), false);
    push(m[1], true);
    last = m.index + m[0].length;
  }
  push(s.slice(last), false);
  if (parts.length) {
    parts[0] = { ...parts[0], text: parts[0].text.trimStart() };
    const end = parts.length - 1;
    parts[end] = { ...parts[end], text: parts[end].text.trimEnd() };
  }
  return parts.filter((p) => p.text !== "");
}

export function fmtNotifDate(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const month = d.toLocaleString("en-US", { month: "short" });
  const time = d.toLocaleString("en-US", { hour: "numeric", minute: "2-digit", hour12: true });
  return `${month}. ${d.getDate()}, ${d.getFullYear()} at ${time}`;
}

export function fmtTime(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return ageLabel(d, Date.now(), (sec) => `${sec}s ago`);
}

const OF_MINUTE_MS = 60_000;

// OF cuts money-notification createdAt to the minute: its seconds are not real.
export function fmtMoneyAge(iso?: string, arrivedMs?: number, nowMs = relayNow()): string {
  const created = iso ? Date.parse(iso) : NaN;
  const base = arrivedMs == null ? created
    : Number.isNaN(created) ? arrivedMs : Math.min(arrivedMs, created + OF_MINUTE_MS);
  if (Number.isNaN(base)) return "";
  return ageLabel(new Date(base), nowMs, () => "now");
}

const ARRIVALS_CAP = 500;
const moneyArrivals = new Map<string, number>();

export function noteMoneyArrival(aid: string, id: string | number, at = relayNow()): void {
  const key = `${aid}:${id}`;
  if (moneyArrivals.has(key)) return;
  moneyArrivals.set(key, at);
  if (moneyArrivals.size > ARRIVALS_CAP) moneyArrivals.delete(moneyArrivals.keys().next().value!);
}

export function moneyArrivalOf(aid: string, id: string | number | undefined): number | undefined {
  return id == null ? undefined : moneyArrivals.get(`${aid}:${id}`);
}

function ageLabel(d: Date, nowMs: number, underMinute: (sec: number) => string): string {
  const sec = Math.max(0, Math.floor((nowMs - d.getTime()) / 1000));
  if (sec < 60) return underMinute(sec);
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min}m ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h ago`;
  const day = Math.floor(hr / 24);
  if (day < 30) return `${day}d ago`;
  return d.toLocaleDateString([], { month: "short", day: "numeric" });
}

export function stickerFor(k: NotifTypeKey | null): string {
  switch (k) {
    case "message":    return "💬";
    case "purchases":  return "💰";
    case "tip":        return "💸";
    case "subscribed": return "⭐";
    case "mentioned":  return "@";
    case "commented":  return "💭";
    case "favorited":  return "♡";
    default:           return "🔔";
  }
}

export function labelFor(k: NotifTypeKey | null, raw: string): string {
  switch (k) {
    case "message":    return "New message";
    case "purchases":  return "Purchase";
    case "tip":        return "Tip received";
    case "subscribed": return "New subscriber";
    case "mentioned":  return "Mentioned you";
    case "commented":  return "Commented";
    case "favorited":  return "Liked";
    default:           return raw || "Notification";
  }
}

const escRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export function actionText(text: string, user: { name?: string; username?: string } | null | undefined): string {
  let out = text.trim();
  for (const part of [user?.name, user?.username && `@${user.username}`]) {
    if (part) out = out.replace(new RegExp(`^${escRe(part)}\\s*`, "i"), "");
  }
  return out || text.trim();
}

export function stripLeadingFanName(text: string, name?: string | null): string {
  const trimmed = name?.trim();
  if (!trimmed) return text;
  if (text.startsWith(`${trimmed} `) || text.startsWith(`${trimmed}\u00a0`)) {
    return text.slice(trimmed.length).trimStart();
  }
  return text;
}

export function stripLeadingFanNameParts(parts: NotifTextPart[], name?: string | null): NotifTextPart[] {
  const [first, ...rest] = parts;
  if (!first || first.link) return parts;
  const text = stripLeadingFanName(first.text, name);
  if (text === first.text) return parts;
  return text ? [{ ...first, text }, ...rest] : rest;
}
