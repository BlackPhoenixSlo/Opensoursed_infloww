import { ofPreviewText } from "./ofRichText";

export const SETTLE_MS = 30_000;

export type BlockReason = "upload" | "price" | "paid_empty" | "updating";

export interface Carry { draft: string; attach: string; step: string }

export interface Snap extends Carry { chat: string; cursor: string }

export interface EpisodeCtx { fg: number; snap: Snap; saved: (chat: string) => Snap }

export interface Sendable {
  text: string;
  price?: number;
  lockedText?: boolean;
  ids?: readonly (number | string)[];
  previews?: readonly (number | string)[];
  uploads?: number;
  script?: { scriptId: string; scriptStep: number } | null;
}

type WaitKind = "wait.send.blocked" | "wait.script.blocked";

interface Wait { kind: WaitKind; reason: BlockReason; accountId: string | null; chat: string; fg0: number }

type Sent = Record<keyof Carry, boolean>;

interface Episode {
  accountId: string | null;
  on: boolean;
  offAt: number | null;
  start: Snap;
  blocked0: number | null;
  acceptedAt: number | null;
  refused: number;
  sent: Sent;
  waits: readonly Wait[];
}

export interface EpisodeState { ep: Episode | null; out: readonly EpisodeRow[] }

export type EpisodeRow =
  | { kind: "wait.send.blocked"; meta: { accountId: string | null; fgMs: number; reason: BlockReason } }
  | { kind: "wait.script.blocked"; meta: { accountId: string | null; fgMs: number } }
  | {
    kind: "update.recovery";
    meta: {
      accountId: string | null; blockedMs: number; sendsRefused: number; draftKept: boolean; attachKept: boolean;
      scriptPlaceKept: boolean;
    };
  };

export type EpisodeAction =
  | { type: "updating"; on: boolean; accountId: string | null }
  | { type: "refused"; what: "send" | "step"; reason: BlockReason; accountId: string | null; chat: string; held?: Carry }
  | { type: "accepted"; chat: string; sent?: Carry }
  | { type: "flush" }
  | { type: "settle" };

const NOT_SENT: Sent = { draft: false, attach: false, step: false };

function fp(s: string): string {
  if (!s) return "";
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 0x01000193);
  return (h >>> 0).toString(36);
}

export function carryOf(s: Sendable): Carry {
  const price = s.price != null && s.price > 0 ? s.price : 0;
  const ids = s.ids ?? [];
  const uploads = s.uploads ?? 0;
  const paid = price > 0;
  return {
    draft: fp(ofPreviewText(s.text)),
    attach: ids.length > 0 || uploads > 0 || paid
      ? fp(JSON.stringify([ids, price, paid && !!s.lockedText, paid ? s.previews ?? [] : [], uploads]))
      : "",
    step: s.script ? `${s.script.scriptId}:${s.script.scriptStep}` : "",
  };
}

export function snapOf(s: Sendable, chat: string, cursor: { scriptId: string; step: number } | null): Snap {
  return { ...carryOf(s), chat, cursor: cursor ? `${cursor.scriptId}:${cursor.step}` : "" };
}

export function episodeInit(): EpisodeState {
  return { ep: null, out: [] };
}

export function nextSettleIn(state: EpisodeState, fg: number): number | null {
  const { ep } = state;
  return ep && !ep.on && ep.offAt != null ? Math.max(0, SETTLE_MS - (fg - ep.offAt)) : null;
}

const opened = (accountId: string | null, c: EpisodeCtx, on: boolean): Episode => ({
  accountId, on, offAt: on ? null : c.fg, start: c.snap, blocked0: null, acceptedAt: null, refused: 0,
  sent: NOT_SENT, waits: [],
});

function waitRow(w: Wait, end: number): EpisodeRow {
  const fgMs = Math.max(0, end - w.fg0);
  return w.kind === "wait.send.blocked"
    ? { kind: w.kind, meta: { accountId: w.accountId, fgMs, reason: w.reason } }
    : { kind: w.kind, meta: { accountId: w.accountId, fgMs } };
}

const snapAt = (c: EpisodeCtx, chat: string): Snap => (c.snap.chat === chat ? c.snap : c.saved(chat));

function recovery(ep: Episode, c: EpisodeCtx, end: number): EpisodeRow {
  const s = ep.start;
  const last = snapAt(c, s.chat);
  const kept = (f: keyof Carry) => s[f] === last[f] || ep.sent[f];
  return {
    kind: "update.recovery",
    meta: {
      accountId: ep.accountId, blockedMs: ep.blocked0 == null ? 0 : Math.max(0, (ep.acceptedAt ?? end) - ep.blocked0),
      sendsRefused: ep.refused, draftKept: kept("draft"), attachKept: kept("attach"),
      scriptPlaceKept: (s.step === last.step && s.cursor === last.cursor) || ep.sent.step ||
        (s.step !== "" && last.cursor === s.step),
    },
  };
}

const closed = (ep: Episode, c: EpisodeCtx, end: number): EpisodeRow[] =>
  [...ep.waits.map((w) => waitRow(w, end)), recovery(ep, c, end)];

export function episodeReduce(state: EpisodeState, a: EpisodeAction, c: EpisodeCtx): EpisodeState {
  const { ep } = state;
  const same = { ep, out: [] };
  switch (a.type) {
    case "updating":
      if (a.on) return { ep: !ep ? opened(a.accountId, c, true) : ep.on ? ep : { ...ep, on: true, offAt: null }, out: [] };
      return ep?.on ? { ep: { ...ep, on: false, offAt: c.fg }, out: [] } : same;
    case "refused": {
      if (ep && !ep.on && a.reason !== "updating") return same;
      const base = ep ?? (a.reason === "updating" ? opened(a.accountId, c, false) : null);
      if (!base) return same;
      const wait: Wait = {
        kind: a.what === "step" ? "wait.script.blocked" : "wait.send.blocked", reason: a.reason, accountId: a.accountId,
        chat: a.chat, fg0: c.fg,
      };
      const at = snapAt(c, a.chat);
      const h = a.held;
      const start = h ? { ...at, draft: h.draft || at.draft, attach: h.attach || at.attach, step: h.step || at.step } : at;
      return {
        ep: {
          ...base, accountId: base.accountId ?? a.accountId, refused: base.refused + 1, waits: [...base.waits, wait],
          ...(base.blocked0 == null && { blocked0: c.fg, start, sent: NOT_SENT }),
        },
        out: [],
      };
    }
    case "accepted": {
      if (!ep) return same;
      const mine = ep.waits.filter((w) => w.chat === a.chat);
      const rest = ep.waits.filter((w) => w.chat !== a.chat);
      const out = mine.map((w) => waitRow(w, c.fg));
      if (a.chat !== ep.start.chat) return { ep: { ...ep, waits: rest }, out };
      const s = ep.start;
      const hit = (f: keyof Carry) => ep.sent[f] || (s[f] !== "" && a.sent?.[f] === s[f]);
      const next: Episode = {
        ...ep, waits: rest,
        acceptedAt: ep.blocked0 != null ? ep.acceptedAt ?? c.fg : ep.acceptedAt,
        sent: { draft: hit("draft"), attach: hit("attach"), step: hit("step") },
      };
      return next.on ? { ep: next, out } : { ep: null, out: [...out, ...closed(next, c, c.fg)] };
    }
    case "flush":
      if (!ep) return same;
      return { ep: null, out: ep.on ? ep.waits.map((w) => waitRow(w, c.fg)) : closed(ep, c, ep.offAt ?? c.fg) };
    case "settle": {
      const left = nextSettleIn(state, c.fg);
      return ep && left === 0 ? { ep: null, out: closed(ep, c, ep.offAt ?? c.fg) } : same;
    }
  }
}
