import {
  canSend, initWelcomeTest, welcomeTestReducer,
  type Bubble, type TurnResponse, type WelcomeTestAction, type WelcomeTestState,
} from "./welcomeTestChat";

export interface Beat { seen_s: number; typing_s: number }
export type Phase = "idle" | "seen" | "typing";
export interface PlaybackState extends WelcomeTestState { shown: number; beats: Beat[]; phase: Phase }
export type PlaybackAction = WelcomeTestAction | { type: "next" } | { type: "skip" };

export const initPlayback = (): PlaybackState => ({ ...initWelcomeTest(), shown: 0, beats: [], phase: "idle" });

export const playing = (s: PlaybackState): boolean => s.beats.length > 0;

const sellTail = (s: PlaybackState): boolean => s.messages.slice(s.shown).every((b) => b.sell);

export const canSendNow = (s: PlaybackState): boolean => canSend(s) && (!playing(s) || sellTail(s));

export function beatsOf(added: Bubble[], r: TurnResponse): Beat[] {
  const pace = r.done ? undefined : r.turn?.pace;
  const sell = r.closing_ppv && r.sell ? r.sell.typing_s : [];
  const text = r.typing_s ?? [];
  const typing = r.done ? [...text, ...sell] : [...sell, ...text];
  const hold = pace?.on ? pace.hold_s : 0;
  let k = 0;
  let held = false;
  return added.map((b) => {
    if (b.ppv) return { seen_s: 0, typing_s: 0 };
    const typing_s = typing[k++] ?? 0;
    const seen_s = held ? 0 : hold;
    held = true;
    return { seen_s, typing_s };
  });
}

function settle(s: PlaybackState): PlaybackState {
  let { shown, beats, phase } = s;
  while (beats.length) {
    if (phase === "idle") phase = "seen";
    if (phase === "seen" && beats[0].seen_s <= 0) phase = "typing";
    if (phase === "typing" && beats[0].typing_s <= 0) {
      shown += 1;
      beats = beats.slice(1);
      phase = "seen";
      continue;
    }
    break;
  }
  return beats.length ? { ...s, shown, beats, phase } : { ...s, shown: s.messages.length, beats, phase: "idle" };
}

const BLOCKED_WHILE_PLAYING = new Set<string>(["send", "bought"]);

export function playbackReducer(s: PlaybackState, a: PlaybackAction): PlaybackState {
  switch (a.type) {
    case "next":
      if (!playing(s)) return s;
      if (s.phase === "seen") return settle({ ...s, phase: "typing" });
      return settle({ ...s, shown: s.shown + 1, beats: s.beats.slice(1), phase: "seen" });
    case "skip":
      return playing(s) ? { ...s, shown: s.messages.length, beats: [], phase: "idle" } : s;
  }
  let from = s;
  if (playing(s) && BLOCKED_WHILE_PLAYING.has(a.type)) {
    if (!sellTail(s)) return s;
    from = { ...s, messages: s.messages.slice(0, s.shown), beats: [], phase: "idle" };
  }
  const n = welcomeTestReducer(from, a);
  if (n === from) return s;
  if (a.type === "start") return { ...n, shown: n.messages.length, beats: [], phase: "idle" };
  if (a.type === "result") {
    const at = from.messages.length;
    if (openingWelcome(from)) return { ...n, shown: n.messages.length, beats: [], phase: "idle" };
    return settle({ ...n, shown: at, beats: beatsOf(n.messages.slice(at), a.result), phase: "idle" });
  }
  return settle({ ...n, shown: from.shown, beats: from.beats, phase: from.phase });
}

export function waitMs(s: PlaybackState): number | null {
  if (!playing(s)) return null;
  const b = s.beats[0];
  return Math.round((s.phase === "seen" ? b.seen_s : b.typing_s) * 1000);
}

export function seenShown(s: PlaybackState): boolean {
  const last = s.messages[s.shown - 1];
  return last?.dir === "in" && (s.inFlight || s.phase === "seen");
}

const openingWelcome = (s: PlaybackState) => s.welcome !== null && s.messages.length === 0;

export function typingShown(s: PlaybackState): boolean {
  return s.phase === "typing" || (s.inFlight && !seenShown(s) && !openingWelcome(s));
}
