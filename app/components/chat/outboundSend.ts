export const TRANSLATE_MAX = 3000;

export interface SubmitOpts {
  delayMinutes?: number;
  text?: string;
  advance?: boolean;
  english?: boolean;
}

export type SendPlan =
  | { kind: "original" }
  | { kind: "translate"; target: string }
  | { kind: "blocked"; why: "too-long" };

export type OutboundSendStatus =
  | { kind: "idle" }
  | { kind: "translating" }
  | { kind: "failed" | "too-long"; draft: string; opts: SubmitOpts };

export function autoTarget({ on, allowed, language }: {
  on: boolean; allowed: boolean; language: string | null;
}): string | null {
  return on && allowed && language && language !== "en" ? language : null;
}

export function sendPlan({ target, text, opts }: { target: string | null; text: string; opts?: SubmitOpts }): SendPlan {
  const body = text.trim();
  if (!target || !body || opts?.text !== undefined || opts?.english) return { kind: "original" };
  if (body.length > TRANSLATE_MAX) return { kind: "blocked", why: "too-long" };
  return { kind: "translate", target };
}
