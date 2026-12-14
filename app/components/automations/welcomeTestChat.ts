import { type PicFields, type PicRatingView, probsLine } from "@/lib/picRating";

import { type SecondDiscountWhen } from "./welcomeTuning";

export type Dir = "in" | "out";
export interface Bubble { dir: Dir; text: string; gif?: string; tag?: string; photo?: string; desc?: string; ppv?: ClosingPpv; sell?: true; unsent?: true }
export type Part = string | { gif: string; tag: string };
export type GifMode = "skip" | "held" | "force" | "force_solo";
export interface GifMeta { mode: GifMode; why: string; tag: string | null; delay_s?: number | null }
export interface ClosingPpv {
  text: string; price_cents: number; media_ids: number[]; offer?: string | null; why?: string;
  bundle?: { photos: number; videos: number } | null;
}
export interface ClosingMissing { why: "not_set" | "not_described" | "no_tease" | "nothing_left"; items?: number; described?: number }
export interface SellView { arm: "sell" | "control" | "off"; n: number; parts: string[]; typing_s: number[] }
export type FanState = Record<string, unknown> & { rate?: (Record<string, unknown> & { discounts?: number }) | null };
export type Facts = Record<string, string | boolean>;
export type EndReason = "gathered" | "cutoff" | "bought" | "rated" | "rerated" | "no_pic" | "flagged" | "graduated" | "early_ask" | "stop";
export type RateStep = "chat" | "ask" | "offer" | "tease" | "nudge" | "rate" | "reask" | "rated" | "graduate" | "finish"
  | "nopic" | "rated_nopic";
export type DiscountPpv = ClosingPpv & { pct: number };
interface PicSeen {
  bucket: string | null; desc: string | null; score?: number | null; fields?: PicFields | null;
  probs?: Record<string, number> | null;
  json?: Record<string, unknown> | null;
}
export interface RateView extends PicSeen {
  step: RateStep; turns: number; after: number; asked: boolean;
  trigger?: "haggle" | "content" | null;
  arm?: "offer" | "tease" | null;
  nudges?: number;
  nudge_cap?: number;
  asks?: number;
  ask_cap?: number;
  discount_ppv?: DiscountPpv | null;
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
  emoji?: string | null;
}

export interface BotView extends PicSeen {
  step: "opener" | "rate" | "rated" | "rerated" | "reask" | "blocked" | "no_keys" | "rated_ask" | "face_reask"
    | "face_only" | "flagged" | "rate_pic_reasked" | "rated_nopic";
  kind?: "package" | "dick" | "face" | null;
  discount_ppv?: DiscountPpv | null;
}
export interface EarlyView { step: "tease" | "close"; asked_n: number }
export interface SignalView { fired: string[]; fallback: string | null }
interface TurnCommon {
  typing_s: number[]; fan_state: FanState; facts: Facts; nickname?: string; fan_msg_n: number; cutoff: number; rate?: RateView | null; bot?: BotView | null;
  early?: EarlyView | null;
  sell?: SellView | null;
  signal?: SignalView | null;
  reopen?: SecondDiscountWhen;
  photo_desc?: string | null;
}
export type TurnResponse =
  | (TurnCommon & { done: false; parts: Part[]; turn?: TurnMeta; closing_ppv?: ClosingPpv | null; graduated?: true })
  | (TurnCommon & { done: true; reason: EndReason; closing_ppv: ClosingPpv | null; parts?: Part[]; closing_missing?: ClosingMissing | null });

export interface TurnPayload {
  account_id: string;
  chat_id: string;
  messages: { dir: Dir; text: string; unsent?: true; desc?: string }[];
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
  signals: Record<number, SignalView>;
  marks: number[];
  reopen: SecondDiscountWhen;
  fanMsgN: number;
  cutoff: number | null;
  text: string;
  inFlight: boolean;
  dropped: number;
  rejoined: number;
  error: string | null;
  ended: { reason: EndReason; ppv: ClosingPpv | null; missing?: ClosingMissing } | null;
  sell: SellView | null;
  rate: RateView | null;
  photo: string | null;
  turnPhoto: string | null;
  buying: boolean;
  bot: BotView | null;
  early: EarlyView | null;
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
  | { type: "failed"; chatId: string; seq: number; error: string }
  | { type: "dropped"; chatId: string; seq: number; error: string; visible: boolean }
  | { type: "visible" };

export const FAN_TEXT_MAX = 2000;
export const FAN_NAME_MAX = 60;

export const initWelcomeTest = (): WelcomeTestState => ({
  chatId: null, seq: 0, messages: [], fanState: {}, facts: {}, fanName: "JerkKing6767", nickname: "", turns: {}, signals: {}, marks: [], reopen: "any", fanMsgN: 0, cutoff: null, text: "",
  inFlight: false, dropped: 0, rejoined: 0, error: null, ended: null, sell: null, rate: null, photo: null, turnPhoto: null, buying: false,
  bot: null, early: null, ratingJson: null, welcome: null, picking: 0,
});

const discountsOf = (s: WelcomeTestState): number => s.fanState.rate?.discounts ?? 0;

export const inRateStep = (s: WelcomeTestState): boolean => s.fanState.rate != null && discountsOf(s) === 0;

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

export const rejoining = (s: WelcomeTestState): boolean => s.inFlight && s.rejoined === s.seq;

const GATEWAY_DROPS = new Set([502, 503, 504]);

export function droppedRequest(e: unknown): boolean {
  if (e instanceof TypeError || (e instanceof DOMException && e.name === "AbortError")) return true;
  const r = e as { status?: unknown; body?: unknown } | null;
  return typeof r?.status === "number" && GATEWAY_DROPS.has(r.status) && (r.body as { detail?: unknown } | null)?.detail == null;
}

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
      const sent = r.photo_desc ? withDesc(s.messages, r.photo_desc) : s.messages;
      const base = {
        ...s, inFlight: false, turnPhoto: null, buying: false, fanState: r.fan_state, facts: r.facts, nickname: r.nickname ?? s.nickname, fanMsgN: r.fan_msg_n,
        cutoff: r.cutoff, rate: r.rate ?? s.rate, bot: r.bot ?? null, early: r.early ?? s.early,
        sell: r.sell === undefined ? s.sell : r.sell, ratingJson: r.rate?.json ?? r.bot?.json ?? s.ratingJson,
        reopen: r.reopen ?? s.reopen,
      };
      const out = (r.parts ?? []).map(bubbleOf);
      const disc = r.rate?.discount_ppv ?? r.bot?.discount_ppv;
      const extra = disc ? [{ dir: "out" as const, text: disc.text, ppv: disc }] : [];
      const ppv = r.closing_ppv
        ? [{ dir: "out" as const, text: r.closing_ppv.text, ppv: r.closing_ppv },
          ...(r.sell?.parts ?? []).map((text) => ({ dir: "out" as const, text, sell: true as const }))] : [];
      if (r.done) {
        return { ...base, messages: [...sent, ...out, ...extra, ...ppv], ended: { reason: r.reason, ppv: r.closing_ppv, ...(r.closing_missing ? { missing: r.closing_missing } : {}) } };
      }
      const messages = [...sent, ...ppv, ...out, ...extra];
      const turns = r.turn && out.length ? { ...s.turns, [messages.length - 1]: r.turn } : s.turns;
      const signals = r.signal && out.length ? { ...s.signals, [messages.length - 1]: r.signal } : s.signals;
      const lastOut = messages.findLastIndex((b) => b.dir === "out");
      const marks = r.graduated && !s.marks.some((i) => i > lastOut) ? [...s.marks, messages.length - 1] : s.marks;
      return { ...base, turns, signals, marks, messages };
    }
    case "failed":
      if (!isCurrent(s, a)) return s;
      return { ...s, inFlight: false, error: a.error };
    case "dropped":
      if (!isCurrent(s, a)) return s;
      if (s.rejoined === s.seq) return { ...s, inFlight: false, error: a.error };
      return a.visible ? { ...s, rejoined: s.seq } : { ...s, dropped: s.seq };
    case "visible":
      return s.inFlight && s.dropped === s.seq && s.rejoined !== s.seq ? { ...s, rejoined: s.seq } : s;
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

export const withDesc = (messages: Bubble[], desc: string): Bubble[] => {
  const i = messages.findLastIndex((b) => b.dir === "in" && b.photo !== undefined);
  return i < 0 ? messages : messages.map((b, j) => (j === i ? { ...b, desc } : b));
};

export const buildTurnPayload = (
  s: WelcomeTestState, accountId: string, tuning: Record<string, unknown> | null = null,
): TurnPayload | null =>
  s.chatId === null ? null : {
    account_id: accountId, chat_id: s.chatId, messages: s.messages.map(({ dir, text, unsent, desc }) => ({ dir, text, ...(unsent ? { unsent } : {}), ...(desc ? { desc } : {}) })),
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
  graduated: "Graduated — your team takes over",
  stop: "He asked to stop — no reply, fan skip-listed",
};

const GRADUATED_MARKS: Record<SecondDiscountWhen, string> = {
  any: "Welcome chat ends here — the fan moves to the normal chat automations; a bot question or any message while one discount is unbought re-opens it",
  ask: "Welcome chat ends here — the fan moves to the normal chat automations; only a bot question or a cheaper-price ask re-opens it",
  never: "Welcome chat ends here — the fan moves to the normal chat automations; 2nd discount is off, only a bot question re-opens it",
};

export const graduatedMark = (s: WelcomeTestState): string => GRADUATED_MARKS[s.reopen];

export function endLine(s: WelcomeTestState): string | null {
  if (!s.ended || endError(s)) return null;
  if (s.ended.reason === "rated" && !(s.rate?.discount_ppv ?? s.bot?.discount_ppv)) {
    return "Rated — no discount available, your team takes over";
  }
  return RATE_ENDS[s.ended.reason] ?? (s.ended.ppv ? "Chat ended — your team takes over" : "Chat ended (no closing PPV set)");
}

const count = (v: number) => v.toLocaleString("en-US");

export function endError(s: WelcomeTestState): { text: string; describe: boolean } | null {
  const m = s.ended && !s.ended.ppv && !RATE_ENDS[s.ended.reason] ? s.ended.missing : undefined;
  if (!m || m.why === "not_set") return null;
  const items = m.items ?? 0, described = m.described ?? 0;
  if (m.why === "nothing_left") {
    return { text: "No closing PPV: everything in the folders this rule sells from was already sent to him or he owns it.", describe: false };
  }
  if (items === 0) {
    return { text: "No closing PPV: the vault has no pics or vids yet, so there is nothing to sell.", describe: false };
  }
  if (m.why === "not_described") {
    return {
      text: `No closing PPV: none of the ${count(items)} vault items are described yet, so there is nothing to sell. Describe the vault first.`,
      describe: true,
    };
  }
  return {
    text: `No closing PPV: only ${count(described)} of the ${count(items)} vault items are described and none fits a tease PPV. Describe more of the vault.`,
    describe: described < items,
  };
}

const BOT_STEP: Record<BotView["step"], string> = {
  opener: "sent the bot lines, waiting for a pic", rate: "his pic, not rated", rated: "rated his pic",
  rerated: "re-rated his new pic against the last",
  reask: "asked for a clearer pic",
  blocked: "skipped: the persona forbids admitting AI", no_keys: "skipped: no Qwen/Jev key",
  rated_ask: "already rated, sent the rated-fan lines, waiting for a face + dick pic",
  face_reask: "face only: a line about his face, then asked again", face_only: "face only again, chat goes on",
  flagged: "paused: the pic might show someone under 18",
  rate_pic_reasked: "no pic yet, asked again", rated_nopic: "no pic after the asks, 2nd discount sent anyway",
};

const odds = (v: PicSeen): string[] => {
  const line = probsLine(v.probs);
  return line ? [`odds: ${line}`] : [];
};

export function botLine(s: WelcomeTestState): string | null {
  const b = s.bot;
  if (!b) return botWaiting(s) ? "Bot opener: waiting for a pic" : null;
  const parts = [`Bot opener: ${BOT_STEP[b.step]}`];
  if (b.discount_ppv) parts.push(`2nd discount PPV sent ($${b.discount_ppv.price_cents / 100}, ${b.discount_ppv.pct}% off)`);
  if (b.bucket) parts.push(`Jev: ${b.bucket}`, ...odds(b));
  else if (b.step === "rate") parts.push("Jev: no answer");
  if (b.kind) parts.push(`photo: ${b.kind}`);
  if (b.desc) parts.push(`saw: ${b.desc}`);
  return parts.join(" · ");
}

export function earlyLine(s: WelcomeTestState): string | null {
  const e = s.early;
  if (!e) return null;
  const line = `early close: asked for pic at ${e.asked_n}`;
  return e.step === "tease" ? `${line} · teasing, closing PPV next` : line;
}

const STEP_LABEL: Record<Exclude<RateStep, "rated">, string> = {
  chat: "chatting", ask: "asked for a pic", offer: "offered a discount for his pic",
  tease: "teased, discount offer next", nudge: "nudged him for his pic", rate: "rating his pic", reask: "asked for a clearer pic",
  graduate: "graduating", finish: "finishing", nopic: "no pic yet, discount anyway",
  rated_nopic: "no pic after the asks, discount PPV sent anyway — graduated",
};

const RATED_STEP: Record<SecondDiscountWhen, string> = {
  any: "rated, discount PPV sent — his next message gets a reply + the 2nd discount ask",
  ask: "rated, discount PPV sent — graduated, only a bot or cheaper-price ask gets a reply",
  never: "rated, discount PPV sent — graduated, only a bot question gets a reply",
};

const TRIGGER_LABEL: Record<NonNullable<RateView["trigger"]>, string> = { haggle: "discount ask", content: "content ask" };

export function rateLine(s: WelcomeTestState): string | null {
  const r = s.rate;
  if (!r) return null;
  const step = r.asked && r.step === "chat" ? "asked, waiting for a pic" : r.step === "rated" ? RATED_STEP[s.reopen] : STEP_LABEL[r.step];
  const parts = [`Rate step: ${step}`];
  if (r.trigger) parts.push(`${TRIGGER_LABEL[r.trigger]} → rate offer`);
  if (r.arm) parts.push(`arm ${r.arm}`);
  if (r.nudge_cap) parts.push(`nudge ${r.nudges ?? 0}/${r.nudge_cap}`);
  if (r.ask_cap) parts.push(`asks ${r.asks ?? 0}/${r.ask_cap}, then discount anyway`);
  parts.push(`his turns ${r.turns}/${r.after} ${r.asked ? "since the ask" : "since the PPV, no buy"}`);
  if (r.bucket) parts.push(`Jev: ${r.bucket}`, ...odds(r));
  else if (r.step === "rate") parts.push("Jev: no answer (not rated)");
  if (r.desc) parts.push(`saw: ${r.desc}`);
  return parts.join(" · ");
}

const SELL_ARM: Record<SellView["arm"], string> = {
  sell: "sell arm", control: "control arm (split test, none sent)", off: "off",
};

export const sellLine = (sell: SellView | null): string | null =>
  sell ? `Sell bubbles: ${SELL_ARM[sell.arm]} · N ${sell.n}` : null;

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
    ...(t.emoji ? [t.emoji] : []),
  ].join(" · ");
}

const QUESTION_LABEL: Record<string, string> = { price_reaction: "price: wants lower" };

export function signalLine(sig: SignalView | null | undefined): string | null {
  if (!sig) return null;
  const fallback = sig.fallback && sig.fallback !== "not_due" ? sig.fallback : null;
  const parts = sig.fired.map((q) => QUESTION_LABEL[q] ?? q.replaceAll("_", " "));
  if (fallback) parts.push("Jev out", fallback.startsWith("error:") ? "error" : fallback.replaceAll("_", " "));
  return parts.join(" · ") || null;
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
