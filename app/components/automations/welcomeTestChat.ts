import { type PicFields, probsLine } from "@/lib/picRating";

export type Dir = "in" | "out";
export interface Bubble { dir: Dir; text: string; gif?: string; tag?: string; photo?: string; ppv?: ClosingPpv }
export type Part = string | { gif: string; tag: string };
export interface GifMeta { mode: string; why: string; tag: string | null; delay_s?: number | null }
export interface ClosingPpv {
  text: string; price_cents: number; media_ids: number[]; offer?: string | null; why?: string;
  bundle?: { photos: number; videos: number } | null;
}
export type FanState = Record<string, unknown>;
export type Facts = Record<string, string | boolean>;
export type EndReason = "gathered" | "cutoff" | "bought" | "rated" | "rerated" | "no_pic" | "flagged" | "graduated";
export type RateStep = "chat" | "ask" | "rate" | "reask" | "graduate" | "finish";
interface PicSeen {
  bucket: string | null; desc: string | null; score?: number | null; fields?: PicFields | null;
  probs?: Record<string, number> | null;
}
export interface RateView extends PicSeen {
  step: RateStep; turns: number; after: number; asked: boolean;
  discount_ppv?: (ClosingPpv & { pct: number }) | null;
}

export interface PaceJson {
  on: boolean; kind: string; read_s: number; think_s: number; target_s: number; spent_s: number; hold_s: number;
  typing_s: number[];
}
export interface TurnMeta {
  pace: PaceJson;
  jev: {
    kind: string | null; pick: string | null; fired: string[]; gif_fits?: number | null; gif_alone?: number | null;
  } | null;
  gif?: GifMeta;
  extract_ran: boolean;
  asked: string | null;
}

export interface BotView extends PicSeen {
  step: "opener" | "rate" | "rated" | "rerated" | "reask" | "blocked" | "no_keys";
}
interface TurnCommon {
  typing_s: number[]; fan_state: FanState; facts: Facts; fan_msg_n: number; cutoff: number; rate?: RateView | null; bot?: BotView | null;
}
export type TurnResponse =
  | (TurnCommon & { done: false; parts: Part[]; turn?: TurnMeta; closing_ppv?: ClosingPpv | null })
  | (TurnCommon & { done: true; reason: EndReason; closing_ppv: ClosingPpv | null; parts?: Part[] });

export interface TurnPayload {
  account_id: string;
  chat_id: string;
  messages: { dir: Dir; text: string }[];
  fan_state: FanState;
  tuning?: Record<string, unknown>;
  photo?: string;
  bought?: true;
  bot_opener?: true;
}

export interface WelcomeTestState {
  chatId: string | null;
  seq: number;
  messages: Bubble[];
  fanState: FanState;
  facts: Facts;
  turns: Record<number, TurnMeta>;
  fanMsgN: number;
  cutoff: number | null;
  text: string;
  inFlight: boolean;
  error: string | null;
  ended: { reason: EndReason; ppv: ClosingPpv | null } | null;
  rate: RateView | null;
  photo: string | null;
  turnPhoto: string | null;
  buying: boolean;
  botOpener: boolean;
  bot: BotView | null;
}

export type WelcomeTestAction =
  | { type: "start"; chatId: string }
  | { type: "edit"; text: string }
  | { type: "send" }
  | { type: "attach"; photo: string }
  | { type: "detach" }
  | { type: "bought" }
  | { type: "bot_opener"; on: boolean }
  | { type: "retry" }
  | { type: "result"; chatId: string; seq: number; result: TurnResponse }
  | { type: "failed"; chatId: string; seq: number; error: string };

export const FAN_TEXT_MAX = 2000;

export const initWelcomeTest = (): WelcomeTestState => ({
  chatId: null, seq: 0, messages: [], fanState: {}, facts: {}, turns: {}, fanMsgN: 0, cutoff: null, text: "",
  inFlight: false, error: null, ended: null, rate: null, photo: null, turnPhoto: null, buying: false,
  botOpener: false, bot: null,
});

export const inRateStep = (s: WelcomeTestState): boolean => s.fanState.rate != null;

export const botWaiting = (s: WelcomeTestState): boolean => {
  const b = s.fanState.bot as { rated?: boolean } | null | undefined;
  return !!b && !b.rated && !inRateStep(s);
};

export const photoStep = (s: WelcomeTestState): boolean => inRateStep(s) || s.fanState.bot != null;

const idle = (s: WelcomeTestState) => s.chatId !== null && !s.inFlight && !s.error && !s.ended;

export const canSend = (s: WelcomeTestState): boolean =>
  idle(s) && (s.text.trim() !== "" || s.photo !== null) && s.text.length <= FAN_TEXT_MAX;

export const canAttach = (s: WelcomeTestState): boolean => idle(s) && photoStep(s);

export const canBuy = (s: WelcomeTestState): boolean => idle(s) && inRateStep(s);

const isCurrent = (s: WelcomeTestState, a: { chatId: string; seq: number }) =>
  s.inFlight && a.chatId === s.chatId && a.seq === s.seq;

const bubbleOf = (p: Part): Bubble =>
  typeof p === "string" ? { dir: "out", text: p } : { dir: "out", text: "", gif: p.gif, tag: p.tag };

export function welcomeTestReducer(s: WelcomeTestState, a: WelcomeTestAction): WelcomeTestState {
  switch (a.type) {
    case "start":
      return { ...initWelcomeTest(), botOpener: s.botOpener, chatId: a.chatId, seq: s.seq + 1, inFlight: true };
    case "bot_opener":
      return { ...s, botOpener: a.on };
    case "edit":
      return { ...s, text: a.text };
    case "send": {
      if (!canSend(s)) return s;
      const b: Bubble = s.photo ? { dir: "in", text: s.text.trim(), photo: s.photo } : { dir: "in", text: s.text.trim() };
      return { ...s, messages: [...s.messages, b], text: "", photo: null, turnPhoto: s.photo, seq: s.seq + 1, inFlight: true };
    }
    case "attach":
      return canAttach(s) ? { ...s, photo: a.photo } : s;
    case "detach":
      return { ...s, photo: null };
    case "bought":
      return canBuy(s) ? { ...s, buying: true, seq: s.seq + 1, inFlight: true } : s;
    case "retry":
      if (s.inFlight || !s.error || s.chatId === null) return s;
      return { ...s, error: null, seq: s.seq + 1, inFlight: true };
    case "result": {
      if (!isCurrent(s, a)) return s;
      const r = a.result;
      const base = {
        ...s, inFlight: false, turnPhoto: null, buying: false, fanState: r.fan_state, facts: r.facts, fanMsgN: r.fan_msg_n,
        cutoff: r.cutoff, rate: r.rate ?? s.rate, bot: r.bot ?? null,
      };
      const out = (r.parts ?? []).map(bubbleOf);
      if (r.done) {
        const disc = r.rate?.discount_ppv;
        const extra = disc ? [{ dir: "out" as const, text: disc.text, ppv: disc }] : [];
        return { ...base, messages: [...s.messages, ...out, ...extra], ended: { reason: r.reason, ppv: r.closing_ppv } };
      }
      const ppv = r.closing_ppv ? [{ dir: "out" as const, text: r.closing_ppv.text, ppv: r.closing_ppv }] : [];
      const messages = [...s.messages, ...ppv, ...out];
      const turns = r.turn && out.length ? { ...s.turns, [messages.length - 1]: r.turn } : s.turns;
      return { ...base, turns, messages };
    }
    case "failed":
      if (!isCurrent(s, a)) return s;
      return { ...s, inFlight: false, error: a.error };
  }
}

export const buildTurnPayload = (
  s: WelcomeTestState, accountId: string, tuning: Record<string, unknown> | null = null,
): TurnPayload | null =>
  s.chatId === null ? null : {
    account_id: accountId, chat_id: s.chatId, messages: s.messages.map(({ dir, text }) => ({ dir, text })),
    fan_state: s.fanState, ...(tuning ? { tuning } : {}), ...(s.turnPhoto ? { photo: s.turnPhoto } : {}),
    ...(s.buying ? { bought: true as const } : {}), ...(s.botOpener ? { bot_opener: true as const } : {}),
  };

export const settingsLine = (tuning: unknown, unsaved: boolean): string =>
  tuning && unsaved ? "Uses your unsaved changes" : unsaved ? "Uses the saved settings (fix the errors above to test your changes)"
    : "Uses the saved settings";

const RATE_ENDS: Partial<Record<EndReason, string>> = {
  bought: "He bought the PPV — graduated, your team takes over",
  rated: "Rated + discount PPV sent — graduated, your team takes over",
  rerated: "Re-rated against his last pic, no second discount — graduated, your team takes over",
  no_pic: "No pic after the ask — graduated, your team takes over",
  flagged: "Pic flagged for a human — no reply, fan paused, nothing stored",
  graduated: "Rate his pic is off — graduated, your team takes over",
};

export function endLine(s: WelcomeTestState): string | null {
  if (!s.ended) return null;
  return RATE_ENDS[s.ended.reason] ?? (s.ended.ppv ? "Chat ended — your team takes over" : "Chat ended (no closing PPV set)");
}

const BOT_STEP: Record<BotView["step"], string> = {
  opener: "sent the bot lines, waiting for a pic", rate: "his pic, not rated", rated: "rated his pic",
  rerated: "re-rated his new pic against the last",
  reask: "asked for a clearer pic",
  blocked: "skipped: the persona forbids admitting AI", no_keys: "skipped: no Qwen/Jev key",
};

const odds = (v: PicSeen): string[] => {
  const line = probsLine(v.probs);
  return line ? [`odds: ${line}`] : [];
};

export function botLine(s: WelcomeTestState): string | null {
  const b = s.bot;
  if (!b) return botWaiting(s) ? "Bot opener: waiting for a pic" : null;
  const parts = [`Bot opener: ${BOT_STEP[b.step]}`];
  if (b.bucket) parts.push(`Jev: ${b.bucket}`, ...odds(b));
  else if (b.step === "rate") parts.push("Jev: no answer");
  if (b.desc) parts.push(`saw: ${b.desc}`);
  return parts.join(" · ");
}

const STEP_LABEL: Record<RateStep, string> = {
  chat: "chatting", ask: "asked for a pic", rate: "rating his pic", reask: "asked for a clearer pic",
  graduate: "graduating", finish: "finishing",
};

export function rateLine(s: WelcomeTestState): string | null {
  const r = s.rate;
  if (!r) return null;
  const parts = [`Rate step: ${r.asked && r.step === "chat" ? "asked, waiting for a pic" : STEP_LABEL[r.step]}`,
    `his turns ${r.turns}/${r.after} ${r.asked ? "since the ask" : "since the PPV, no buy"}`];
  if (r.bucket) parts.push(`Jev: ${r.bucket}`, ...odds(r));
  else if (r.step === "rate") parts.push("Jev: no answer (not rated)");
  if (r.desc) parts.push(`saw: ${r.desc}`);
  return parts.join(" · ");
}

export function pickLine(ppv: ClosingPpv): string {
  const what = ppv.offer ? `Offer: ${ppv.offer}` : "Standard";
  const n = (k: number, w: string) => `${k} ${w}${k === 1 ? "" : "s"}`;
  const size = ppv.bundle ? `bundle ${n(ppv.bundle.photos, "pic")} + ${n(ppv.bundle.videos, "vid")}` : `${ppv.media_ids.length} media`;
  return [what, `$${ppv.price_cents / 100}`, size, ppv.why].filter(Boolean).join(" · ");
}

const FACT_LABELS: [string, string][] = [
  ["real_name", "name"], ["his_age", "age"], ["home_city", "city"], ["home_country", "country"],
  ["occupation", "job"], ["hobbies", "hobbies"], ["recent_events", "lately"], ["fetishes", "into"],
];

export function factsLine(facts: Facts): string {
  const parts = FACT_LABELS.flatMap(([k, label]) => (typeof facts[k] === "string" && facts[k] ? [`${label}: ${facts[k]}`] : []));
  const likes = [facts.likes_boobs && "boobs", facts.likes_ass && "ass"].filter(Boolean);
  if (likes.length) parts.push(`likes: ${likes.join(", ")}`);
  return parts.length ? `Learned: ${parts.join(" · ")}` : "Learned: nothing yet";
}

export function progressLine(s: WelcomeTestState): string | null {
  return s.cutoff === null ? null : `Fan messages ${s.fanMsgN}/${s.cutoff}`;
}

const sec = (v: number) => `${Math.round(v * 10) / 10}s`;

export function paceLine(t: TurnMeta): string {
  const p = t.pace;
  const kind = t.jev ? p.kind : `${p.kind} (no Jev)`;
  const typing = p.typing_s.map(sec).join(" + ") || "0s";
  const wait = p.on ? `wait ${sec(p.hold_s)}` : `timing off, would wait ${sec(p.hold_s)}`;
  return [
    kind,
    `read ${sec(p.read_s)} + think ${sec(p.think_s)} = ${sec(p.target_s)}`,
    `AI took ${sec(p.spent_s)}`,
    wait,
    `typing ${typing}`,
    t.extract_ran ? "facts checked" : "facts skipped",
    t.asked ? `asked ${t.asked}` : "asked nothing",
  ].join(" · ");
}

export function gifLine(t: TurnMeta): string | null {
  if (!t.gif) return null;
  const { mode, why, tag, delay_s: delay } = t.gif;
  const verdict = mode === "allow" ? "GIF offered" : mode === "solo" ? "GIF alone" : "no GIF";
  const after = delay == null ? "" : ` after ${sec(delay)}`;
  const sent = mode === "skip" ? "" : tag ? ` · sent ${tag}${after}` : " · writer added none";
  return `${verdict} (${why})${sent}`;
}
