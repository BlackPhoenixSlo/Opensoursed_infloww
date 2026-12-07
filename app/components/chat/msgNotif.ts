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
  | { kind: "none" }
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

export const msgKey = (accountId: string, messageId: string) => `${accountId}:${messageId}`;
export const toastIdOf = (messageId: string) => `m${messageId}`;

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
      const key = msgKey(a.accountId, a.messageId);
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
      if (shown.length >= RATE_MAX) return { ...s, seen, shown, live: withLive(s, a.accountId, null), out: NONE };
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

export function canPop(g: { on: boolean; visible: boolean; known: boolean; chatOpen: boolean }): boolean {
  return g.on && g.visible && g.known && !g.chatOpen;
}

export function moreLabel(creator: string, more: number): string {
  return more > 0 ? `${creator} · +${more} more` : creator;
}
