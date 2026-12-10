import { type PicFields, type PicRatingView, probsLine } from "@/lib/picRating";

export type Dir = "in" | "out";
export interface Bubble { dir: Dir; text: string; gif?: string; tag?: string; photo?: string; ppv?: ClosingPpv }
export type Part = string | { gif: string; tag: string };
export type GifMode = "skip" | "held" | "force" | "force_solo";
export interface GifMeta { mode: GifMode; why: string; tag: string | null; delay_s?: number | null }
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
  json?: Record<string, unknown> | null;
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
  step: "opener" | "rate" | "rated" | "rerated" | "reask" | "blocked" | "no_keys" | "rated_ask" | "face_reask"
    | "face_only" | "flagged";
  kind?: "package" | "dick" | "face" | null;
}
interface TurnCommon {
  typing_s: number[]; fan_state: FanState; facts: Facts; nickname?: string; fan_msg_n: number; cutoff: number; rate?: RateView | null; bot?: BotView | null;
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
  fan_name?: string;
  welcome?: string;
}

export interface WelcomeTestState {
  chatId: string | null;
  seq: number;
  messages: Bubble[];
  fanState: FanState;
  facts: Facts;
  fanName: string;
  nickname: string;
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
  bot: BotView | null;
  ratingJson: Record<string, unknown> | null;
  welcome: string | null;
  picking: number;
}

export type WelcomeTestAction =
  | { type: "start"; chatId: string; welcome?: string }
  | { type: "edit"; text: string }
  | { type: "send" }
  | { type: "picking" }
  | { type: "attach"; photo: string; chatId: string | null; pick: number }
  | { type: "detach" }
  | { type: "bought" }
  | { type: "fan_name"; name: string }
  | { type: "retry" }
  | { type: "result"; chatId: string; seq: number; result: TurnResponse }
  | { type: "failed"; chatId: string; seq: number; error: string };

export const FAN_TEXT_MAX = 2000;
export const FAN_NAME_MAX = 60;

export const initWelcomeTest = (): WelcomeTestState => ({
  chatId: null, seq: 0, messages: [], fanState: {}, facts: {}, fanName: "JerkKing6767", nickname: "", turns: {}, fanMsgN: 0, cutoff: null, text: "",
  inFlight: false, error: null, ended: null, rate: null, photo: null, turnPhoto: null, buying: false,
  bot: null, ratingJson: null, welcome: null, picking: 0,
});

export const inRateStep = (s: WelcomeTestState): boolean => s.fanState.rate != null;

export const botWaiting = (s: WelcomeTestState): boolean => {
  const b = s.fanState.bot as { rated?: boolean } | null | undefined;
  return !!b && !b.rated && !inRateStep(s);
};

export const chatTitle = (s: WelcomeTestState): string => s.nickname || s.fanName.trim() || "Fan";

export const photoStep = (s: WelcomeTestState): boolean => inRateStep(s) || s.fanState.bot != null;

const idle = (s: WelcomeTestState) => s.chatId !== null && !s.inFlight && !s.error && !s.ended;

export const canSend = (s: WelcomeTestState): boolean =>
  idle(s) && (s.text.trim() !== "" || s.photo !== null) && s.text.length <= FAN_TEXT_MAX;

export const canAttach = idle;

export const canBuy = (s: WelcomeTestState): boolean => idle(s) && inRateStep(s);

const isCurrent = (s: WelcomeTestState, a: { chatId: string; seq: number }) =>
  s.inFlight && a.chatId === s.chatId && a.seq === s.seq;

const bubbleOf = (p: Part): Bubble =>
  typeof p === "string" ? { dir: "out", text: p } : { dir: "out", text: "", gif: p.gif, tag: p.tag };

export function nextPick(s: WelcomeTestState): { chatId: string | null; pick: number } {
  return { chatId: s.chatId, pick: s.picking + 1 };
}

export function welcomeTestReducer(s: WelcomeTestState, a: WelcomeTestAction): WelcomeTestState {
  switch (a.type) {
    case "start": {
      const welcome = a.welcome?.trim() || null;
      return { ...initWelcomeTest(), fanName: s.fanName, chatId: a.chatId, seq: s.seq + 1, picking: s.picking + 1, welcome, inFlight: true };
    }
    case "fan_name":
      return { ...s, fanName: a.name.slice(0, FAN_NAME_MAX), nickname: "" };
    case "edit":
      return { ...s, text: a.text };
    case "send": {
      if (!canSend(s)) return s;
      const b: Bubble = s.photo ? { dir: "in", text: s.text.trim(), photo: s.photo } : { dir: "in", text: s.text.trim() };
      return { ...s, messages: [...s.messages, b], text: "", photo: null, turnPhoto: s.photo, seq: s.seq + 1, inFlight: true };
    }
    case "picking":
      return { ...s, picking: s.picking + 1 };
    case "attach":
      if (a.pick !== s.picking || a.chatId !== s.chatId) return s;
      return canAttach(s) ? { ...s, photo: a.photo, picking: s.picking + 1 } : s;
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
        ...s, inFlight: false, turnPhoto: null, buying: false, fanState: r.fan_state, facts: r.facts, nickname: r.nickname ?? s.nickname, fanMsgN: r.fan_msg_n,
        cutoff: r.cutoff, rate: r.rate ?? s.rate, bot: r.bot ?? null,
        ratingJson: r.rate?.json ?? r.bot?.json ?? s.ratingJson,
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

interface WelcomeRule { kind: string; is_enabled: boolean; payload: Record<string, unknown> | null }

export function automationWelcome(rules: WelcomeRule[]): string | null {
  for (const r of rules) {
    if (r.kind !== "send_welcome" || !r.is_enabled) continue;
    const raw = r.payload?.message;
    const first = (Array.isArray(raw) ? raw : [raw]).find((m): m is string => typeof m === "string" && m.trim() !== "");
    if (first) return first.trim();
  }
  return null;
}

export const buildTurnPayload = (
  s: WelcomeTestState, accountId: string, tuning: Record<string, unknown> | null = null,
): TurnPayload | null =>
  s.chatId === null ? null : {
    account_id: accountId, chat_id: s.chatId, messages: s.messages.map(({ dir, text }) => ({ dir, text })),
    fan_state: s.fanState, ...(tuning ? { tuning } : {}), ...(s.turnPhoto ? { photo: s.turnPhoto } : {}),
    ...(s.buying ? { bought: true as const } : {}),
    ...(s.fanName.trim() ? { fan_name: s.fanName.trim() } : {}),
    ...(s.welcome && s.messages.length === 0 ? { welcome: s.welcome } : {}),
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
  rated_ask: "already rated, sent the rated-fan lines, waiting for a face + dick pic",
  face_reask: "face only: a line about his face, then asked again", face_only: "face only again, chat goes on",
  flagged: "paused: the pic might show someone under 18",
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
  if (b.kind) parts.push(`photo: ${b.kind}`);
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
  ["real_name", "Name"], ["his_age", "Age"], ["home_city", "City"], ["home_country", "Country"],
  ["occupation", "Job"], ["hobbies", "Hobbies"], ["recent_events", "Lately"], ["fetishes", "Into"],
];

export function fanCardRows(facts: Facts): [string, string][] {
  const rows = FACT_LABELS.map(([k, label]): [string, string] =>
    [label, typeof facts[k] === "string" && facts[k] ? (facts[k] as string) : "—"]);
  const likes = [facts.likes_boobs && "boobs", facts.likes_ass && "ass"].filter(Boolean);
  rows.push(["Likes", likes.length ? likes.join(", ") : "—"]);
  return rows;
}

export const latestRating = (s: WelcomeTestState): PicRatingView | null => {
  const r = s.fanState.ratings;
  return Array.isArray(r) && r.length ? (r[0] as PicRatingView) : null;
};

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
  const verdict = mode === "force" ? "GIF sent" : mode === "force_solo" ? "GIF replaces text"
    : mode === "held" ? "GIF held" : "no GIF";
  const after = delay == null ? "" : ` after ${sec(delay)}`;
  const sent = mode === "skip" || mode === "held" ? "" : !tag ? " · writer added none" : mode === "force" ? ` · ${tag}${after}` : ` · sent ${tag}${after}`;
  return `${verdict} (${why})${sent}`;
}
