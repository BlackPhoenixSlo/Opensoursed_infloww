export type NumKey = "max_turns" | "reply_temperature" | "reply_max_chars" | "history_tail" | "read_wpm"
  | "rate_after_exchanges" | "rate_discount_pct" | "bot_opener_pct" | "gif_only_pct"
  | "early_close_lead" | "early_tease_turns" | "haggle_tease_pct" | "haggle_max_nudges"
  | "sell_min" | "sell_max" | "sell_pct" | "rate_nopic_asks" | "rate_nopic_wait_min"
  | "bot_max_fan_messages" | "old_fan_warmup";
export type ListKey = "style_variants" | "breather_variants" | "bot_opener_lines" | "bot_rated_lines";
export type TextKey = "rate_ask_line" | "rate_discount_caption" | "rate_unclear_line" | "welcome_line"
  | "rate_nopic_caption" | "rate_reask_line" | "rate_discount_headline";
export type SwitchKey = "gifs_on" | "emojis_on" | "early_close" | "haggle_nudge_on" | "sell_on" | "personal_caption_on"
  | "personal_ask_on" | "rich_rate_on" | "react_first_on";
export type PctKey = "gif_pct" | "emoji_pct";
export type SecondDiscountWhen = "any" | "ask" | "never";
export type TuningField = NumKey | ListKey | SwitchKey | PctKey | TextKey | "questions" | "pace_on" | "think_s"
  | "rate_pic" | "gif_ladder" | "second_discount_when";

export interface QuestionJson { key: string; on?: boolean; wording?: string[] }
export interface TuningJson {
  max_turns: number;
  questions: QuestionJson[];
  style_variants: string[];
  breather_variants: string[];
  reply_temperature: number;
  reply_max_chars: number;
  history_tail: number;
  pace_on: boolean;
  read_wpm: number;
  think_s: Record<string, [number, number]>;
  gifs_on: boolean;
  gif_pct: number | null;
  gif_ladder: number[];
  gif_only_pct: number;
  emojis_on: boolean;
  emoji_pct: number | null;
  rate_pic: boolean;
  rate_after_exchanges: number;
  rate_discount_pct: number;
  rate_ask_line: string;
  rate_discount_caption: string;
  rate_unclear_line: string;
  rate_nopic_asks: number;
  rate_nopic_wait_min: number;
  bot_max_fan_messages: number;
  old_fan_warmup: number;
  rate_nopic_caption: string;
  rate_reask_line: string;
  bot_opener_pct: number;
  bot_opener_lines: string[];
  bot_rated_lines: string[];
  welcome_line: string;
  early_close: boolean;
  early_close_lead: number;
  early_tease_turns: number;
  haggle_tease_pct: number;
  haggle_nudge_on: boolean;
  haggle_max_nudges: number;
  sell_on: boolean;
  sell_min: number;
  sell_max: number;
  sell_pct: number;
  personal_caption_on: boolean;
  personal_ask_on: boolean;
  rate_discount_headline: string;
  rich_rate_on: boolean;
  react_first_on: boolean;
  second_discount_when: SecondDiscountWhen;
}
export interface TuningMeta {
  defaults: TuningJson;
  limits: Record<NumKey, [number, number]> & {
    variants_max: number; text_max: number; think_max: number; kinds: string[]; ladder_max: number;
  };
}

export interface QuestionDraft { key: string; on: boolean; wording: string[] }
export interface TuningDraft {
  max_turns: string;
  reply_temperature: string;
  reply_max_chars: string;
  history_tail: string;
  read_wpm: string;
  pace_on: boolean;
  think_s: Record<string, [string, string]>;
  questions: QuestionDraft[];
  style_variants: string[];
  breather_variants: string[];
  gifs_on: boolean;
  gif_pct: string;
  gif_ladder: string;
  gif_only_pct: string;
  emojis_on: boolean;
  emoji_pct: string;
  rate_pic: boolean;
  rate_after_exchanges: string;
  rate_discount_pct: string;
  rate_ask_line: string;
  rate_discount_caption: string;
  rate_unclear_line: string;
  rate_nopic_asks: string;
  rate_nopic_wait_min: string;
  bot_max_fan_messages: string;
  old_fan_warmup: string;
  rate_nopic_caption: string;
  rate_reask_line: string;
  bot_opener_pct: string;
  bot_opener_lines: string[];
  bot_rated_lines: string[];
  welcome_line: string;
  early_close: boolean;
  early_close_lead: string;
  early_tease_turns: string;
  haggle_tease_pct: string;
  haggle_nudge_on: boolean;
  haggle_max_nudges: string;
  sell_on: boolean;
  sell_min: string;
  sell_max: string;
  sell_pct: string;
  personal_caption_on: boolean;
  personal_ask_on: boolean;
  rate_discount_headline: string;
  rich_rate_on: boolean;
  react_first_on: boolean;
  second_discount_when: SecondDiscountWhen;
}

export type TuningAction =
  | { type: "num"; k: NumKey; v: string }
  | { type: "text"; k: TextKey; v: string }
  | { type: "pace_on"; on: boolean }
  | { type: "switch"; k: SwitchKey; on: boolean }
  | { type: "pct"; k: PctKey; v: string }
  | { type: "ladder"; v: string }
  | { type: "rate_pic"; on: boolean }
  | { type: "second_discount_when"; v: SecondDiscountWhen }
  | { type: "think"; kind: string; i: 0 | 1; v: string }
  | { type: "q_on"; key: string; on: boolean }
  | { type: "q_move"; key: string; dir: -1 | 1 }
  | { type: "q_wording"; key: string; i: number; v: string }
  | { type: "line"; list: ListKey; i: number; v: string }
  | { type: "line_add"; list: ListKey }
  | { type: "line_remove"; list: ListKey; i: number }
  | { type: "reset"; field: TuningField; defaults: TuningDraft }
  | { type: "q_reset_wording"; key: string; defaults: TuningDraft };

export const NUM_KEYS: NumKey[] = ["max_turns", "reply_temperature", "reply_max_chars", "history_tail", "read_wpm",
  "rate_after_exchanges", "rate_discount_pct", "bot_opener_pct", "gif_only_pct", "early_close_lead",
  "early_tease_turns", "haggle_tease_pct", "haggle_max_nudges", "sell_min", "sell_max", "sell_pct", "rate_nopic_asks",
  "rate_nopic_wait_min", "bot_max_fan_messages", "old_fan_warmup"];
export const LIST_KEYS: ListKey[] = ["style_variants", "breather_variants", "bot_opener_lines", "bot_rated_lines"];
export const EMPTY_OK_LISTS: ListKey[] = ["bot_rated_lines"];
const minLines = (k: ListKey) => (EMPTY_OK_LISTS.includes(k) ? 0 : 1);
export const SWITCH_KEYS: SwitchKey[] = ["gifs_on", "emojis_on", "early_close", "haggle_nudge_on", "sell_on",
  "personal_caption_on", "personal_ask_on", "rich_rate_on", "react_first_on"];
export const PCT_KEYS: PctKey[] = ["gif_pct", "emoji_pct"];
export const SECOND_DISCOUNT_WHEN: { value: SecondDiscountWhen; label: string }[] = [
  { value: "any", label: "Any message" },
  { value: "ask", label: "Price ask or bot question" },
  { value: "never", label: "Never" },
];
const whenOk = (v: unknown): v is SecondDiscountWhen => SECOND_DISCOUNT_WHEN.some((o) => o.value === v);
export const TEXT_KEYS: TextKey[] = ["rate_ask_line", "rate_discount_caption", "rate_unclear_line", "welcome_line",
  "rate_nopic_caption", "rate_reask_line", "rate_discount_headline"];

export const QUESTION_LABELS: Record<string, string> = {
  name: "Name", age: "Age", location: "Where he lives", job: "Job", hobbies: "Hobbies",
  recent_events: "What's new in his life", boobs_ass: "Boobs or ass",
};
export const KIND_LABELS: Record<string, string> = {
  simple: "Simple (hi, thanks, yes/no)", standard: "Standard", complex: "Complex (needs thought)",
  sensitive: "Sensitive (emotional)",
};
export const LOCATION_LINES = ["Nothing known yet", "Only his city known ({city})", "Only his country known ({country})"];

export const knobFieldId = (key: string) => `wc-knob-${key}`;

export function tuningMetaOf(knob: { default?: unknown; limits?: unknown } | undefined): TuningMeta | null {
  const d = knob?.default as TuningJson | undefined;
  const l = knob?.limits as TuningMeta["limits"] | undefined;
  return d && typeof d === "object" && Array.isArray(d.questions) && l ? { defaults: d, limits: l } : null;
}

const text = (v: unknown, fallback: string) => (typeof v === "string" && v.trim() ? v : fallback);
const strings = (v: unknown): string[] | null =>
  Array.isArray(v) && v.length > 0 && v.every((s) => typeof s === "string") ? (v as string[]) : null;
const stringsOrEmpty = (v: unknown): string[] | null =>
  Array.isArray(v) && v.every((s) => typeof s === "string") ? (v as string[]) : null;
const num = (v: unknown, fallback: number) => (typeof v === "number" && Number.isFinite(v) ? v : fallback);
const pair = (v: unknown): [number, number] | null =>
  Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === "number" && Number.isFinite(x))
    ? [v[0] as number, v[1] as number] : null;

const ladderNums = (v: string) => v.split(/[\s,]+/).filter(Boolean).map(Number);
const ladderOk = (v: unknown, max: number): v is number[] => Array.isArray(v) && v.length >= 1 && v.length <= max
  && v.every((x) => typeof x === "number" && Number.isFinite(x) && x >= 0 && x <= 1);

export function parseLadder(v: string, max: number): number[] | null {
  const xs = ladderNums(v);
  return ladderOk(xs, max) ? xs : null;
}

const pctOk = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v) && v >= 0 && v <= 100;
const pctDraft = (v: unknown, fallback: unknown) => (pctOk(v) ? String(v) : pctOk(fallback) ? String(fallback) : "");
const bool = (v: unknown, fallback: unknown) => (typeof v === "boolean" ? v : fallback !== false);

function thinkDraft(stored: unknown, meta: TuningMeta): Record<string, [string, string]> {
  const t = (stored && typeof stored === "object" ? stored : {}) as Record<string, unknown>;
  const out: Record<string, [string, string]> = {};
  for (const k of meta.limits.kinds) {
    const p = pair(t[k]) ?? pair(meta.defaults.think_s[k]) ?? [0, 0];
    out[k] = [String(p[0]), String(p[1])];
  }
  return out;
}

export function draftOf(stored: unknown, meta: TuningMeta, legacyHistoryTail?: unknown): TuningDraft {
  const t = (stored && typeof stored === "object" ? stored : {}) as Partial<Record<keyof TuningJson, unknown>>;
  const d = meta.defaults;
  const historyTail = t.history_tail ?? legacyHistoryTail;
  const [historyMin, historyMax] = meta.limits.history_tail;
  const byKey = new Map(d.questions.map((q) => [q.key, q]));
  const picked: QuestionDraft[] = [];
  for (const q of Array.isArray(t.questions) ? (t.questions as QuestionJson[]) : []) {
    const def = q && byKey.get(q.key);
    if (!def || picked.some((p) => p.key === q.key)) continue;
    const w = strings(q.wording);
    picked.push({ key: q.key, on: q.on !== false, wording: w && w.length === def.wording!.length ? [...w] : [...def.wording!] });
  }
  for (const q of d.questions) {
    if (!picked.some((p) => p.key === q.key)) picked.push({ key: q.key, on: true, wording: [...q.wording!] });
  }
  return {
    max_turns: String(num(t.max_turns, d.max_turns)),
    reply_temperature: String(num(t.reply_temperature, d.reply_temperature)),
    reply_max_chars: String(num(t.reply_max_chars, d.reply_max_chars)),
    history_tail: String(typeof historyTail === "number" && Number.isInteger(historyTail)
      ? Math.min(Math.max(historyTail, historyMin), historyMax)
      : d.history_tail),
    read_wpm: String(num(t.read_wpm, d.read_wpm)),
    pace_on: typeof t.pace_on === "boolean" ? t.pace_on : d.pace_on,
    think_s: thinkDraft(t.think_s, meta),
    questions: picked,
    style_variants: [...(strings(t.style_variants) ?? d.style_variants)],
    breather_variants: [...(strings(t.breather_variants) ?? d.breather_variants)],
    gifs_on: bool(t.gifs_on, d.gifs_on),
    gif_pct: pctDraft(t.gif_pct, d.gif_pct),
    gif_ladder: (ladderOk(t.gif_ladder, meta.limits.ladder_max) ? t.gif_ladder : d.gif_ladder).join(", "),
    gif_only_pct: String(num(t.gif_only_pct, d.gif_only_pct)),
    emojis_on: bool(t.emojis_on, d.emojis_on),
    emoji_pct: pctDraft(t.emoji_pct, d.emoji_pct),
    rate_pic: typeof t.rate_pic === "boolean" ? t.rate_pic : d.rate_pic,
    rate_after_exchanges: String(num(t.rate_after_exchanges, d.rate_after_exchanges)),
    rate_discount_pct: String(num(t.rate_discount_pct, d.rate_discount_pct)),
    rate_ask_line: text(t.rate_ask_line, d.rate_ask_line),
    rate_discount_caption: text(t.rate_discount_caption, d.rate_discount_caption),
    rate_unclear_line: text(t.rate_unclear_line, d.rate_unclear_line),
    rate_nopic_asks: String(num(t.rate_nopic_asks, d.rate_nopic_asks)),
    rate_nopic_wait_min: String(num(t.rate_nopic_wait_min, d.rate_nopic_wait_min)),
    bot_max_fan_messages: String(num(t.bot_max_fan_messages, d.bot_max_fan_messages ?? 30)),
    old_fan_warmup: String(num(t.old_fan_warmup, d.old_fan_warmup ?? 2)),
    rate_nopic_caption: text(t.rate_nopic_caption, d.rate_nopic_caption),
    rate_reask_line: text(t.rate_reask_line, d.rate_reask_line),
    bot_opener_pct: String(num(t.bot_opener_pct, d.bot_opener_pct)),
    bot_opener_lines: [...(strings(t.bot_opener_lines) ?? d.bot_opener_lines)],
    bot_rated_lines: [...(stringsOrEmpty(t.bot_rated_lines) ?? d.bot_rated_lines)],
    welcome_line: text(t.welcome_line, d.welcome_line),
    early_close: bool(t.early_close, d.early_close),
    early_close_lead: String(num(t.early_close_lead, d.early_close_lead)),
    early_tease_turns: String(num(t.early_tease_turns, d.early_tease_turns)),
    haggle_tease_pct: String(num(t.haggle_tease_pct, d.haggle_tease_pct)),
    haggle_nudge_on: bool(t.haggle_nudge_on, d.haggle_nudge_on),
    haggle_max_nudges: String(num(t.haggle_max_nudges, d.haggle_max_nudges)),
    sell_on: bool(t.sell_on, d.sell_on),
    sell_min: String(num(t.sell_min, d.sell_min)),
    sell_max: String(num(t.sell_max, d.sell_max)),
    sell_pct: String(num(t.sell_pct, d.sell_pct)),
    personal_caption_on: bool(t.personal_caption_on, d.personal_caption_on),
    personal_ask_on: bool(t.personal_ask_on, d.personal_ask_on),
    rate_discount_headline: text(t.rate_discount_headline, d.rate_discount_headline),
    rich_rate_on: bool(t.rich_rate_on, d.rich_rate_on),
    react_first_on: bool(t.react_first_on, d.react_first_on),
    second_discount_when: whenOk(t.second_discount_when) ? t.second_discount_when : d.second_discount_when,
  };
}

const swap = <T>(xs: T[], i: number, j: number): T[] => {
  if (i < 0 || j < 0 || i >= xs.length || j >= xs.length) return xs;
  const out = [...xs];
  [out[i], out[j]] = [out[j], out[i]];
  return out;
};

const setQ = (d: TuningDraft, key: string, f: (q: QuestionDraft) => QuestionDraft): TuningDraft =>
  ({ ...d, questions: d.questions.map((q) => (q.key === key ? f(q) : q)) });

export function tuningReducer(d: TuningDraft, a: TuningAction): TuningDraft {
  switch (a.type) {
    case "num":
      return { ...d, [a.k]: a.v };
    case "text":
      return { ...d, [a.k]: a.v };
    case "pace_on":
      return { ...d, pace_on: a.on };
    case "switch":
      return { ...d, [a.k]: a.on };
    case "pct":
      return { ...d, [a.k]: a.v };
    case "ladder":
      return { ...d, gif_ladder: a.v };
    case "rate_pic":
      return { ...d, rate_pic: a.on };
    case "second_discount_when":
      return { ...d, second_discount_when: a.v };
    case "think": {
      const cur = d.think_s[a.kind];
      if (!cur) return d;
      const next: [string, string] = a.i === 0 ? [a.v, cur[1]] : [cur[0], a.v];
      return { ...d, think_s: { ...d.think_s, [a.kind]: next } };
    }
    case "q_on":
      return setQ(d, a.key, (q) => ({ ...q, on: a.on }));
    case "q_move": {
      const i = d.questions.findIndex((q) => q.key === a.key);
      const next = swap(d.questions, i, i + a.dir);
      return next === d.questions ? d : { ...d, questions: next };
    }
    case "q_wording":
      return setQ(d, a.key, (q) => ({ ...q, wording: q.wording.map((w, i) => (i === a.i ? a.v : w)) }));
    case "q_reset_wording": {
      const def = a.defaults.questions.find((q) => q.key === a.key);
      return def ? setQ(d, a.key, (q) => ({ ...q, wording: [...def.wording] })) : d;
    }
    case "line":
      return { ...d, [a.list]: d[a.list].map((s, i) => (i === a.i ? a.v : s)) };
    case "line_add":
      return { ...d, [a.list]: [...d[a.list], ""] };
    case "line_remove":
      return d[a.list].length <= minLines(a.list) ? d : { ...d, [a.list]: d[a.list].filter((_, i) => i !== a.i) };
    case "reset": {
      const v = a.defaults[a.field];
      return { ...d, [a.field]: JSON.parse(JSON.stringify(v)) as typeof v };
    }
  }
}

const sameJson = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const thinkNums = (t: TuningDraft["think_s"]) =>
  Object.fromEntries(Object.entries(t).map(([k, [lo, hi]]) => [k, [Number(lo), Number(hi)]]));

export function isDefault(d: TuningDraft, defaults: TuningDraft, field: TuningField): boolean {
  if (NUM_KEYS.includes(field as NumKey)) return Number(d[field as NumKey]) === Number(defaults[field as NumKey]);
  if (field === "think_s") return sameJson(thinkNums(d.think_s), thinkNums(defaults.think_s));
  if (field === "gif_ladder") return sameJson(ladderNums(d.gif_ladder), ladderNums(defaults.gif_ladder));
  if (PCT_KEYS.includes(field as PctKey)) return pctValue(d[field as PctKey]) === pctValue(defaults[field as PctKey]);
  return sameJson(d[field], defaults[field]);
}

export const wordingEdited = (q: QuestionDraft, defaults: TuningDraft): boolean =>
  !sameJson(q.wording, defaults.questions.find((x) => x.key === q.key)?.wording);

const pctValue = (v: string): number | null => (v.trim() === "" ? null : Number(v));

const ranged = (v: string, [lo, hi]: [number, number], whole: boolean): boolean => {
  const n = Number(v);
  return v.trim() !== "" && Number.isFinite(n) && (!whole || Number.isInteger(n)) && n >= lo && n <= hi;
};

const LABELS: Record<TuningField, string> = {
  max_turns: "Max replies", reply_temperature: "Temperature", reply_max_chars: "Max characters",
  history_tail: "History", read_wpm: "Read speed", pace_on: "Human timing", think_s: "Think time",
  style_variants: "Style lines", breather_variants: "Breather lines", questions: "Questions",
  gifs_on: "GIFs", gif_pct: "GIF %", gif_ladder: "GIF ladder", gif_only_pct: "GIF-only %", emojis_on: "Emojis", emoji_pct: "Emoji %",
  rate_pic: "Rate his pic", rate_after_exchanges: "Ask after", rate_discount_pct: "Discount",
  rate_ask_line: "Ask line", rate_discount_caption: "Discount caption", rate_unclear_line: "Clearer-pic line",
  rate_nopic_asks: "Asks before discount anyway", rate_nopic_wait_min: "Silent wait",
  bot_max_fan_messages: "Bot chat cap", old_fan_warmup: "Old fan replies", rate_nopic_caption: "No-pic caption",
  rate_reask_line: "Ask-again line",
  bot_opener_pct: "Bot opener %", bot_opener_lines: "Bot opener lines",
  bot_rated_lines: "Rated-fan bot lines", welcome_line: "Welcome message",
  early_close: "Early close", early_close_lead: "Window opens", early_tease_turns: "Tease turns",
  haggle_tease_pct: "Tease first %", haggle_nudge_on: "Nudges", haggle_max_nudges: "Max nudges",
  sell_on: "Sell bubbles", sell_min: "Bubbles min", sell_max: "Bubbles max", sell_pct: "Sell bubbles %",
  personal_caption_on: "Personal caption", personal_ask_on: "Personal ask",
  rate_discount_headline: "Discount headline", rich_rate_on: "Rich rating",
  react_first_on: "React first", second_discount_when: "2nd discount opens when",
};

export function tuningErrors(d: TuningDraft, meta: TuningMeta): Partial<Record<TuningField, string>> {
  const out: Partial<Record<TuningField, string>> = {};
  const { limits } = meta;
  for (const k of NUM_KEYS) {
    const lim = limits[k];
    if (!lim) continue;
    const [lo, hi] = lim;
    if (!ranged(d[k], lim, k !== "reply_temperature")) out[k] = `${LABELS[k]}: ${lo} to ${hi}.`;
  }
  const lineOk = (s: string) => s.trim() !== "" && s.length <= limits.text_max;
  for (const k of TEXT_KEYS) if (!lineOk(d[k])) out[k] = `${LABELS[k]}: 1 to ${limits.text_max} characters.`;
  for (const k of LIST_KEYS) {
    const xs = d[k];
    if (xs.length < minLines(k) || xs.length > limits.variants_max || !xs.every(lineOk)) {
      out[k] = `${LABELS[k]}: ${minLines(k)} to ${limits.variants_max} lines, each 1 to ${limits.text_max} characters.`;
    }
  }
  const thinkMax: [number, number] = [0, limits.think_max];
  if (!Object.values(d.think_s).every(([lo, hi]) => ranged(lo, thinkMax, false) && ranged(hi, thinkMax, false)
    && Number(lo) <= Number(hi))) {
    out.think_s = `${LABELS.think_s}: 0 to ${limits.think_max} seconds, low first.`;
  }
  for (const k of PCT_KEYS) {
    if (d[k].trim() !== "" && !ranged(d[k], [0, 100], true)) out[k] = `${LABELS[k]}: empty or a whole number 0 to 100.`;
  }
  if (!out.sell_min && !out.sell_max && Number(d.sell_min) > Number(d.sell_max)) {
    out.sell_min = `${LABELS.sell_min}: not above ${LABELS.sell_max}.`;
  }
  if (!parseLadder(d.gif_ladder, meta.limits.ladder_max)) {
    out.gif_ladder = `${LABELS.gif_ladder}: 1 to ${meta.limits.ladder_max} numbers from 0 to 1, comma separated.`;
  }
  if (!d.questions.some((q) => q.on)) out.questions = "Questions: turn at least one on.";
  else if (!d.questions.every((q) => q.wording.every(lineOk))) {
    out.questions = `Questions: each line 1 to ${limits.text_max} characters.`;
  }
  return out;
}

export const firstTuningError = (d: TuningDraft, meta: TuningMeta): string | null =>
  Object.values(tuningErrors(d, meta))[0] ?? null;

export function buildTuning(d: TuningDraft, meta: TuningMeta): Partial<TuningJson> {
  const def = draftOf(meta.defaults, meta);
  const out: Partial<TuningJson> = {};
  for (const k of NUM_KEYS) if (meta.limits[k] && !isDefault(d, def, k)) out[k] = Number(d[k]);
  for (const k of LIST_KEYS) if (!isDefault(d, def, k)) out[k] = [...d[k]];
  if (d.pace_on !== def.pace_on) out.pace_on = d.pace_on;
  for (const k of SWITCH_KEYS) if (d[k] !== def[k]) out[k] = d[k];
  for (const k of PCT_KEYS) if (!isDefault(d, def, k)) out[k] = pctValue(d[k]);
  if (d.rate_pic !== def.rate_pic) out.rate_pic = d.rate_pic;
  if (d.second_discount_when !== def.second_discount_when) out.second_discount_when = d.second_discount_when;
  for (const k of TEXT_KEYS) if (d[k].trim() !== def[k]) out[k] = d[k].trim();
  const ladder = parseLadder(d.gif_ladder, meta.limits.ladder_max);
  if (ladder && !isDefault(d, def, "gif_ladder")) out.gif_ladder = ladder;
  if (!isDefault(d, def, "think_s")) out.think_s = thinkNums(d.think_s) as TuningJson["think_s"];
  if (!isDefault(d, def, "questions")) {
    out.questions = d.questions.map((q) => {
      const dq = def.questions.find((x) => x.key === q.key);
      return sameJson(q.wording, dq?.wording) ? { key: q.key, on: q.on } : { key: q.key, on: q.on, wording: [...q.wording] };
    });
  }
  return out;
}

export const defaultDraft = (meta: TuningMeta): TuningDraft => draftOf(meta.defaults, meta);

export const sameTuning = (a: TuningDraft, b: TuningDraft, meta: TuningMeta): boolean =>
  sameJson(buildTuning(a, meta), buildTuning(b, meta));
