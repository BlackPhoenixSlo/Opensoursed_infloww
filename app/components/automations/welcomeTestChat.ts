export type Dir = "in" | "out";
export interface Bubble { dir: Dir; text: string }
export interface ClosingPpv {
  text: string; price_cents: number; media_ids: number[]; offer?: string | null; why?: string;
}
export type FanState = Record<string, unknown>;
export type Facts = Record<string, string | boolean>;
export type EndReason = "gathered" | "cutoff";

export interface PaceJson {
  on: boolean; kind: string; read_s: number; think_s: number; target_s: number; spent_s: number; hold_s: number;
  typing_s: number[];
}
export interface TurnMeta {
  pace: PaceJson;
  jev: { kind: string | null; pick: string | null; fired: string[] } | null;
  extract_ran: boolean;
  asked: string | null;
}

interface TurnCommon { fan_state: FanState; facts: Facts; fan_msg_n: number; cutoff: number }
export type TurnResponse =
  | (TurnCommon & { done: false; parts: string[]; turn?: TurnMeta })
  | (TurnCommon & { done: true; reason: EndReason; closing_ppv: ClosingPpv | null });

export interface TurnPayload {
  account_id: string;
  chat_id: string;
  messages: Bubble[];
  fan_state: FanState;
  tuning?: Record<string, unknown>;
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
}

export type WelcomeTestAction =
  | { type: "start"; chatId: string }
  | { type: "edit"; text: string }
  | { type: "send" }
  | { type: "retry" }
  | { type: "result"; chatId: string; seq: number; result: TurnResponse }
  | { type: "failed"; chatId: string; seq: number; error: string };

export const FAN_TEXT_MAX = 2000;

export const initWelcomeTest = (): WelcomeTestState => ({
  chatId: null, seq: 0, messages: [], fanState: {}, facts: {}, turns: {}, fanMsgN: 0, cutoff: null, text: "",
  inFlight: false, error: null, ended: null,
});

export const canSend = (s: WelcomeTestState): boolean =>
  s.chatId !== null && !s.inFlight && !s.error && !s.ended && s.text.trim() !== "" && s.text.length <= FAN_TEXT_MAX;

const isCurrent = (s: WelcomeTestState, a: { chatId: string; seq: number }) =>
  s.inFlight && a.chatId === s.chatId && a.seq === s.seq;

export function welcomeTestReducer(s: WelcomeTestState, a: WelcomeTestAction): WelcomeTestState {
  switch (a.type) {
    case "start":
      return { ...initWelcomeTest(), chatId: a.chatId, seq: s.seq + 1, inFlight: true };
    case "edit":
      return { ...s, text: a.text };
    case "send":
      if (!canSend(s)) return s;
      return { ...s, messages: [...s.messages, { dir: "in", text: s.text.trim() }], text: "", seq: s.seq + 1, inFlight: true };
    case "retry":
      if (s.inFlight || !s.error || s.chatId === null) return s;
      return { ...s, error: null, seq: s.seq + 1, inFlight: true };
    case "result": {
      if (!isCurrent(s, a)) return s;
      const r = a.result;
      const base = { ...s, inFlight: false, fanState: r.fan_state, facts: r.facts, fanMsgN: r.fan_msg_n, cutoff: r.cutoff };
      if (r.done) return { ...base, ended: { reason: r.reason, ppv: r.closing_ppv } };
      const turns = r.turn && r.parts.length ? { ...s.turns, [s.messages.length + r.parts.length - 1]: r.turn } : s.turns;
      return { ...base, turns, messages: [...s.messages, ...r.parts.map((text): Bubble => ({ dir: "out", text }))] };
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
    account_id: accountId, chat_id: s.chatId, messages: s.messages, fan_state: s.fanState, ...(tuning ? { tuning } : {}),
  };

export const settingsLine = (tuning: unknown, unsaved: boolean): string =>
  tuning && unsaved ? "Uses your unsaved changes" : unsaved ? "Uses the saved settings (fix the errors above to test your changes)"
    : "Uses the saved settings";

export function endLine(s: WelcomeTestState): string | null {
  if (!s.ended) return null;
  return s.ended.ppv ? "Chat ended — your team takes over" : "Chat ended (no closing PPV set)";
}

export function pickLine(ppv: ClosingPpv): string {
  const what = ppv.offer ? `Offer: ${ppv.offer}` : "Standard";
  return [what, `$${ppv.price_cents / 100}`, `${ppv.media_ids.length} media`, ppv.why].filter(Boolean).join(" · ");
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
