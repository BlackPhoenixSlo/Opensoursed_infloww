import {
  TOAST_TTL_MS, deliverDecision, dismissToast, hasToast, patchToast, pingNotification, pingOsNotification, pushToast,
  type Arrival,
} from "@/components/toastStore";
import type { FanId } from "@/lib/fanId";
import { PLATFORM_NAME, accountPlatform } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relayTypes";
import type { NotificationUser } from "@/lib/moneyRailStorage";
import { notificationHref } from "@/lib/notificationLink";
import type { NotifSettings, NotifTypeKey } from "@/lib/notifSettings";

export const SEEN_MAX = 500;
export const RATE_WINDOW_MS = 10_000;
export const RATE_MAX = 3;

export interface Live {
  key: string;
  toastId: string;
  until: number;
  more: number;
  generic: boolean;
}

export type Outcome =
  | { kind: "none" | "limited" }
  | { kind: "show"; toastId: string }
  | { kind: "more"; toastId: string; more: number }
  | { kind: "text"; toastId: string };

export interface MsgNotifState {
  seen: readonly string[];
  live: Readonly<Record<string, Live>>;
  shown: readonly number[];
  out: Outcome;
}

export type Action =
  | { type: "arrived"; accountId: string; messageId: string; hasText: boolean; at: number; ttlMs: number }
  | { type: "gone"; accountId: string };

const NONE: Outcome = { kind: "none" };

export const INITIAL_MSG_NOTIF: MsgNotifState = { seen: [], live: {}, shown: [], out: NONE };

const msgKey = (accountId: string, messageId: string) => `${accountId}:${messageId}`;
const toastIdOf = (messageId: string) => `m${messageId}`;

function withLive(s: MsgNotifState, accountId: string, live: Live | null): Readonly<Record<string, Live>> {
  const next = { ...s.live };
  if (live) next[accountId] = live;
  else delete next[accountId];
  return next;
}

export function msgNotifReducer(s: MsgNotifState, a: Action): MsgNotifState {
  switch (a.type) {
    case "gone":
      return a.accountId in s.live ? { ...s, live: withLive(s, a.accountId, null), out: NONE } : s;
    case "arrived": {
      const key = msgKey(a.accountId, toastIdOf(a.messageId));
      const cur = s.live[a.accountId];
      const live = cur && cur.until > a.at ? cur : null;
      if (s.seen.includes(key)) {
        // A badge frame (no text) can beat the message frame for the same DM: the later text fills the toast it already made.
        if (a.hasText && live?.key === key && live.generic && live.more === 0) {
          return { ...s, live: withLive(s, a.accountId, { ...live, generic: false }), out: { kind: "text", toastId: live.toastId } };
        }
        return s.out.kind === "none" ? s : { ...s, out: NONE };
      }
      const seen = [...s.seen, key].slice(-SEEN_MAX);
      if (live) {
        const more = live.more + 1;
        return { ...s, seen, live: withLive(s, a.accountId, { ...live, more }), out: { kind: "more", toastId: live.toastId, more } };
      }
      const shown = s.shown.filter((t) => a.at - t < RATE_WINDOW_MS);
      if (shown.length >= RATE_MAX) return { ...s, seen, shown, live: withLive(s, a.accountId, null), out: { kind: "limited" } };
      const toastId = toastIdOf(a.messageId);
      return {
        seen,
        shown: [...shown, a.at],
        live: withLive(s, a.accountId, { key, toastId, until: a.at + a.ttlMs, more: 0, generic: !a.hasText }),
        out: { kind: "show", toastId },
      };
    }
  }
}

export function canPop(g: { visible: boolean; chatOpen: boolean }): boolean {
  return g.visible && !g.chatOpen;
}

export function creatorLabels(accounts: readonly Pick<AccountMeta, "id" | "nickname" | "name" | "platform">[]): Map<string, string> {
  const nameOf = (a: (typeof accounts)[number]) => a.nickname || a.name || a.id;
  const count = new Map<string, number>();
  for (const a of accounts) count.set(nameOf(a), (count.get(nameOf(a)) ?? 0) + 1);
  return new Map(accounts.map((a) => {
    const name = nameOf(a);
    return [a.id, (count.get(name) ?? 0) > 1 ? `${name} · ${PLATFORM_NAME[accountPlatform(a)]}` : name];
  }));
}

export function moreLabel(creator: string, more: number): string {
  return more > 0 ? `${creator} · +${more} more` : creator;
}

let owners = 0;
let state = INITIAL_MSG_NOTIF;

export function ownMsgNotifScreen(): () => void {
  owners += 1;
  return () => { owners -= 1; };
}

export function clearMsgNotif(): void {
  for (const [aid, live] of Object.entries(state.live)) dismissToast(aid, live.toastId);
  state = { ...state, live: {}, out: NONE };
}

export const msgNotifVisible = () => typeof document === "undefined" || document.visibilityState === "visible";

export interface MsgNotifArrival {
  aid: string;
  messageId: string;
  fanId: FanId;
  user: NotificationUser;
  text: string;
  typeKey: NotifTypeKey;
  hasText: boolean;
}

type Delivery =
  | { kind: "push"; arrival: Arrival }
  | { kind: "stream"; arrival: Arrival; settings: NotifSettings }
  | { kind: "red"; arrival: MsgNotifArrival; creator: string };

export function arbitrateMsgNotif(delivery: Delivery): boolean {
  const owns = owners > 0 && msgNotifVisible();
  if (delivery.kind === "push") {
    const { accountId, id } = delivery.arrival;
    return !owns || !state.seen.includes(msgKey(accountId, id));
  }
  if (delivery.kind === "stream") {
    const { arrival, settings } = delivery;
    if (!owns) pingNotification(settings, arrival);
    else if (deliverDecision(settings, arrival)) pingOsNotification(settings, arrival);
    return true;
  }
  const { arrival: n, creator } = delivery;
  const now = Date.now();
  const prev = state.live[n.aid];
  if (prev && !hasToast(n.aid, prev.toastId)) state = msgNotifReducer(state, { type: "gone", accountId: n.aid });
  state = msgNotifReducer(state, {
    type: "arrived", accountId: n.aid, messageId: n.messageId, hasText: n.hasText, at: now, ttlMs: TOAST_TTL_MS,
  });
  const { out } = state;
  if (out.kind === "show") {
    const card = {
      typeKey: n.typeKey,
      rawType: n.typeKey,
      user: n.user,
      text: n.text,
      createdAt: now,
      bubble: false,
      href: notificationHref(n.aid, { ...n.user, id: n.fanId }),
      msgNotif: { creator, more: 0 },
    };
    if (hasToast(n.aid, out.toastId)) patchToast(n.aid, out.toastId, card);
    else pushToast({ ...card, accountId: n.aid, id: out.toastId, expiresAt: now + TOAST_TTL_MS });
  } else if (out.kind === "more") {
    dismissToast(n.aid, toastIdOf(n.messageId));
    patchToast(n.aid, out.toastId, { msgNotif: { creator, more: out.more } });
  } else if (out.kind === "text") {
    patchToast(n.aid, out.toastId, { text: n.text, user: n.user });
  } else if (out.kind === "limited") {
    dismissToast(n.aid, toastIdOf(n.messageId));
  }
  return true;
}
