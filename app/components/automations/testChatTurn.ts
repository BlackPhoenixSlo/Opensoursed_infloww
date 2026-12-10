export type Phase = "idle" | "thinking" | "landing";

export interface TurnLines { queued: string[]; unsending: number | null; replan: boolean; error: string | null }
export const NO_LINES: TurnLines = { queued: [], unsending: null, replan: false, error: null };

const MAX_LEAD = 20;
const full = (s: TurnLines) => s.queued.length > MAX_LEAD;

export interface LinePost { text: string; lead: string[]; overtakes: boolean; replan: boolean }

export type TurnLinesAction =
  | { type: "say"; text: string; phase: Phase }
  | { type: "take" }
  | { type: "unsend"; n: number }
  | { type: "unsent"; replan: boolean }
  | { type: "unsendFailed"; error: string };

export function turnLinesReducer(s: TurnLines, a: TurnLinesAction): TurnLines {
  switch (a.type) {
    case "say": {
      const text = a.text.trim();
      const base = s.error === null ? s : { ...s, error: null };
      return a.phase === "thinking" && text !== "" && !full(s) ? { ...base, queued: [...s.queued, text] } : base;
    }
    case "take":
      if (s.replan) return { ...s, replan: false };
      return s.queued.length ? { ...s, queued: [] } : s;
    case "unsend":
      return s.unsending === null ? { ...s, unsending: a.n, error: null } : s;
    case "unsent":
      return s.unsending === null ? s : { ...s, unsending: null, replan: s.replan || a.replan };
    case "unsendFailed":
      return { ...s, unsending: null, error: a.error };
  }
}

export const canSubmit = (text: string, s: TurnLines): boolean =>
  text.trim() !== "" && s.unsending === null && !s.replan && !full(s);

export const canUnsend = (s: TurnLines, phase: Phase): boolean =>
  phase !== "thinking" && s.unsending === null && s.queued.length === 0 && !s.replan;

export function buildPayload(text: string, phase: Phase): LinePost | null {
  const t = text.trim();
  return phase === "thinking" || t === "" ? null : { text: t, lead: [], overtakes: phase === "landing", replan: false };
}

export function nextPost(s: TurnLines, phase: Phase): LinePost | null {
  if (phase === "thinking") return null;
  if (s.replan) return { text: "", lead: [], overtakes: false, replan: true };
  return s.queued.length
    ? { text: s.queued[s.queued.length - 1], lead: s.queued.slice(0, -1), overtakes: phase === "landing", replan: false }
    : null;
}
