import { canSubmit, canUnsend, NO_LINES, nextPost, turnLinesReducer, type Phase, type TurnLines } from "./testChatTurn";
import { initPlayback, playbackReducer, playing, type PlaybackAction, type PlaybackState } from "./welcomePlayback";
import { canSend, FAN_TEXT_MAX, type Bubble, type FanState } from "./welcomeTestChat";

export interface WelcomeTurnState extends PlaybackState { lines: TurnLines; replyAt: number; prevFan: FanState; replans: number }
export type WelcomeTurnAction = PlaybackAction | { type: "unsend"; n: number };

export const initWelcomeTurn = (): WelcomeTurnState => ({ ...initPlayback(), lines: NO_LINES, replyAt: 0, prevFan: {}, replans: 0 });

const REPLAN_CAP = 3;
const MAX_MESSAGES = 410;
const capped = (s: WelcomeTurnState): boolean => s.replans >= REPLAN_CAP;
const queues = (s: WelcomeTurnState): boolean => s.inFlight || (playing(s) && capped(s));

export const phaseOf = (s: WelcomeTurnState): Phase => (s.inFlight ? "thinking" : playing(s) ? "landing" : "idle");

const canQueue = (s: WelcomeTurnState): boolean =>
  queues(s) && s.chatId !== null && !s.ended && s.photo === null && s.text.length <= FAN_TEXT_MAX && canSubmit(s.text, s.lines)
  && s.messages.length + s.lines.queued.length < MAX_MESSAGES;

export const canSendLine = (s: WelcomeTurnState): boolean => (queues(s) ? canQueue(s) : canSend(s));

export const canUnsendAt = (s: WelcomeTurnState, n: number): boolean => {
  const b = s.messages[n];
  return n < s.shown && b?.dir === "in" && !b.unsent && canUnsend(s.lines, phaseOf(s));
};

function lastWorded(m: Bubble[], before: number): number {
  for (let i = before - 1; i >= 0 && m[i].dir === "in"; i--) if (!m[i].unsent && m[i].text.trim()) return i;
  return -1;
}

function hasTurn(m: Bubble[], before: number): boolean {
  for (let i = before - 1; i >= 0 && m[i].dir === "in"; i--) if (!m[i].unsent) return true;
  return false;
}

function turnPhoto(m: Bubble[], before: number): string | null {
  for (let i = before - 1; i >= 0 && m[i].dir === "in"; i--) {
    const p = m[i].photo;
    if (!m[i].unsent && p) return p;
  }
  return null;
}

function cut(s: WelcomeTurnState): WelcomeTurnState {
  const back = s.shown <= s.replyAt || s.messages.slice(s.shown).some((b) => b.ppv);
  const turns = Object.fromEntries(Object.entries(s.turns).filter(([i]) => Number(i) < s.shown));
  return { ...s, messages: s.messages.slice(0, s.shown), turns, beats: [], phase: "idle", replans: s.replans + 1,
    ...(back ? { fanState: s.prevFan, turnPhoto: turnPhoto(s.messages, s.replyAt) } : {}) };
}

function post(s: WelcomeTurnState): WelcomeTurnState {
  const p = nextPost(s.lines, "idle");
  if (!p) return s;
  const said: Bubble[] = [...p.lead, p.text].filter((t) => t !== "").map((text) => ({ dir: "in", text }));
  const messages = [...s.messages, ...said];
  return { ...s, messages, shown: messages.length, beats: [], phase: "idle",
    lines: turnLinesReducer(s.lines, { type: "take" }), seq: s.seq + 1, inFlight: true, replans: 0 };
}

export function welcomeTurnReducer(s: WelcomeTurnState, a: WelcomeTurnAction): WelcomeTurnState {
  switch (a.type) {
    case "start":
      return { ...s, ...playbackReducer(s, a), lines: NO_LINES, replyAt: 0, prevFan: {}, replans: 0 };
    case "send": {
      if (queues(s)) {
        return canQueue(s) ? { ...s, text: "", lines: turnLinesReducer(s.lines, { type: "say", text: s.text, phase: "thinking" }) } : s;
      }
      if (!playing(s) || !canSend(s)) {
        const n = playbackReducer(s, a);
        return n === s ? s : { ...s, ...n, replans: 0 };
      }
      const c = cut(s);
      const n = playbackReducer(c, a);
      return { ...c, ...n, turnPhoto: n.turnPhoto ?? c.turnPhoto };
    }
    case "result": {
      const n = playbackReducer(s, a);
      if (n === s) return s;
      if (s.lines.queued.length && s.messages.length && !capped(s) && !s.buying) return { ...post(s), replans: s.replans + 1 };
      const landed = { ...s, ...n, replyAt: s.messages.length, prevFan: s.fanState };
      if (!s.lines.queued.length || landed.ended || (capped(s) && playing(landed))) return landed;
      return post({ ...landed, shown: n.messages.length, beats: [], phase: "idle" });
    }
    case "unsend": {
      if (!canUnsendAt(s, a.n)) return s;
      const messages = s.messages.map((b, i): Bubble => (i === a.n ? { ...b, unsent: true } : b));
      const stop = !capped(s) && phaseOf(s) === "landing" && a.n === lastWorded(s.messages, s.replyAt);
      const base = stop ? cut({ ...s, messages }) : { ...s, messages };
      const replan = stop && s.shown <= s.replyAt && hasTurn(messages, s.replyAt);
      const lines = turnLinesReducer(turnLinesReducer(s.lines, { type: "unsend", n: a.n }), { type: "unsent", replan });
      return lines.replan
        ? { ...base, lines: turnLinesReducer(lines, { type: "take" }), seq: s.seq + 1, inFlight: true }
        : { ...base, lines };
    }
    default: {
      const n = playbackReducer(s, a);
      if (n === s) return s;
      const m = { ...s, ...n };
      return playing(s) && !playing(m) && !m.inFlight && !m.ended && m.lines.queued.length ? post(m) : m;
    }
  }
}
