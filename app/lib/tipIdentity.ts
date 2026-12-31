import { ALERT_FRESH_MS, saleSoundFresh } from "@/lib/alertFresh";

export const TIP_PAIR_MS = ALERT_FRESH_MS;
export const TIP_ENTRIES_MAX = 500;

export const isChatId = (id: string) => /^m\d+$/.test(id);

export interface TipSeen {
  aid: string;
  fan: string;
  cents: number | null;
  at?: number;
  ids: readonly string[];
  chatLink?: boolean;
}

type Side = "chat" | "toast";

export interface TipEntry {
  aid: string;
  fan: string;
  cents: number | null;
  at?: number;
  chat?: string;
  toast?: string;
  linked: boolean;
  guessed: boolean;
  chatFirst: boolean;
  chatLink?: boolean;
  alerted?: Side;
}

export interface TipSeeResult {
  entries: TipEntry[];
  ids: readonly string[];
  freed?: string;
}

const idsOfEntry = (e: TipEntry): string[] =>
  (e.chatFirst ? [e.chat, e.toast] : [e.toast, e.chat]).filter((x): x is string => !!x);

const sideOf = (ids: readonly string[]): Side => (ids.some(isChatId) ? "chat" : "toast");
const opens = (e: TipEntry, side: Side) => !e.linked && (side === "chat" ? !!e.toast && !e.chat : !!e.chat && !e.toast);
const findExact = (entries: readonly TipEntry[], aid: string, ids: readonly string[]) =>
  entries.findIndex((e) => e.aid === aid && ids.some((id) => id === e.chat || id === e.toast));

// ASSUMPTION: a toasts tip naming no message is a chat tip only when its text links the fan's chat (`/my/chats/chat/<fan>/`); post tips carry no such link. Such a toast and a chat tip pair in either order: same fan, same known amount, relay send stamps (`__st`) within TIP_PAIR_MS. An unknown amount never guesses; a later frame contradicting a guess splits it and the absorbed frame alerts.
const pairable = (e: TipEntry, t: TipSeen, side: Side) =>
  opens(e, side) && (side === "toast" || !!e.chatLink) && e.aid === t.aid && e.fan === t.fan;

function nearby(entries: readonly TipEntry[], t: TipSeen, side: Side, at: number, now: number): number[] {
  if (t.cents == null || !saleSoundFresh(at, now)) return [];
  const near = entries.flatMap((e, i) => (pairable(e, t, side) && e.cents === t.cents && Math.abs((e.at ?? Infinity) - at) <= TIP_PAIR_MS ? [i] : []));
  return near.sort((a, b) => Math.abs((entries[a].at ?? Infinity) - at) - Math.abs((entries[b].at ?? Infinity) - at));
}

function guess(entries: readonly TipEntry[], t: TipSeen, now: number): number {
  const side = sideOf(t.ids);
  if (t.at == null || (side === "toast" && !t.chatLink)) return -1;
  return nearby(entries, t, side, t.at, now)[0] ?? -1;
}

export function tipIdsOf(entries: readonly TipEntry[], aid: string, ids: readonly string[]): readonly string[] | null {
  const i = findExact(entries, aid, ids);
  return i < 0 ? null : [...new Set([...idsOfEntry(entries[i]), ...ids])];
}

export function lookTip(entries: readonly TipEntry[], t: TipSeen, now: number): readonly string[] {
  const known = tipIdsOf(entries, t.aid, t.ids);
  if (known) return known;
  const side = sideOf(t.ids);
  if (side === "toast" && t.chatLink === false) return t.ids;
  const near = nearby(entries, t, side, t.at ?? now, now);
  return near.length === 1 ? [...idsOfEntry(entries[near[0]]), ...t.ids] : t.ids;
}

export function seeTip(entries: readonly TipEntry[], t: TipSeen, now: number): TipSeeResult {
  const chat = t.ids.find(isChatId);
  const toast = t.ids.find((id) => !isChatId(id));
  const linked = !!chat && !!toast;
  const side = sideOf(t.ids);
  const put = (i: number, e: TipEntry, extra: TipEntry[] = []): TipSeeResult => {
    const next = i < 0 ? [...entries, e] : entries.map((x, j) => (j === i ? e : x));
    return { entries: [...next, ...extra].slice(-TIP_ENTRIES_MAX), ids: idsOfEntry(e) };
  };

  const i = findExact(entries, t.aid, t.ids);
  if (i >= 0) {
    const e = entries[i];
    const otherToast = linked && !!e.toast && e.toast !== toast;
    const otherChat = linked && !!e.chat && e.chat !== chat;
    const otherCents = t.cents != null && e.cents != null && t.cents !== e.cents;
    if (e.guessed && (otherToast || otherChat || otherCents)) {
      const alerter = e.alerted === "chat" ? e.chat : e.alerted === "toast" ? e.toast : undefined;
      const absorbed = e.alerted === "chat" ? e.toast : e.alerted === "toast" ? e.chat : undefined;
      const mineHas = alerter != null && (alerter === chat || alerter === toast);
      const mine: TipEntry = { ...e, chat, toast, linked, guessed: false, cents: t.cents ?? e.cents,
        chatLink: e.chatLink || t.chatLink, chatFirst: mineHas ? e.chatFirst : !!chat, alerted: mineHas ? e.alerted : side };
      const strayChat = e.chat !== chat ? e.chat : undefined;
      const strayToast = e.toast !== toast ? e.toast : undefined;
      const stray: TipEntry = { ...e, chat: strayChat, toast: strayToast, linked: false, guessed: false,
        chatFirst: !!strayChat, alerted: !mineHas ? e.alerted : undefined };
      return { ...put(i, mine, [stray]), freed: absorbed };
    }
    return put(i, { ...e, chat: e.chat ?? chat, toast: e.toast ?? toast, linked: e.linked || linked, cents: e.cents ?? t.cents,
      chatLink: e.chatLink || t.chatLink, alerted: e.alerted ?? side });
  }
  const g = linked ? -1 : guess(entries, t, now);
  if (g >= 0) {
    const e = entries[g];
    return put(g, { ...e, chat: e.chat ?? chat, toast: e.toast ?? toast, cents: e.cents ?? t.cents,
      chatLink: e.chatLink || t.chatLink, guessed: true, alerted: e.alerted ?? side });
  }
  return put(-1, { aid: t.aid, fan: t.fan, cents: t.cents, at: t.at, chat, toast, linked, guessed: false, chatFirst: !!chat,
    chatLink: t.chatLink, alerted: side });
}

export function tipCents(text: string): number | null {
  const m = /\$\s?(\d[\d,]*(?:\.\d{1,2})?)/.exec(text);
  return m ? Math.round(Number(m[1].replace(/,/g, "")) * 100) : null;
}
