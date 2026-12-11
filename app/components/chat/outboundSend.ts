import { ofDocToHtml, parseOfHtml } from "@/lib/ofRichText";
import type { SendIntent } from "./composerDraft";

export const TRANSLATE_MAX = 3000;
export const SEND_TRANSLATE_TIMEOUT_MS = 5_000;

export interface SubmitOpts {
  delayMinutes?: number;
  next?: "advance" | "jump";
  english?: boolean;
}

export type SendPlan =
  | { kind: "original" }
  | { kind: "wait" }
  | { kind: "detect-failed" }
  | { kind: "translate"; target: string }
  | { kind: "blocked"; why: "too-long" };

export type OutboundSendStatus =
  | { kind: "idle" }
  | { kind: "translating" }
  | { kind: "saving" }
  | { kind: "failed"; draft: string; opts: SubmitOpts; intent: SendIntent }
  | { kind: "detect-failed"; draft: string; opts: SubmitOpts }
  | { kind: "too-long"; draft: string; opts: SubmitOpts };

export function autoTarget({ on, allowed, language, detecting, failed }: {
  on: boolean; allowed: boolean; language: string | null; detecting: boolean; failed: boolean;
}) {
  const enabled = on && allowed;
  const unknown = enabled && !language;
  return { target: enabled && language !== "en" ? language : null, detecting: unknown && detecting, failed: unknown && failed };
}

export function sendPlan({ target, detecting, failed, text, opts }: {
  target: string | null; detecting: boolean; failed: boolean; text: string; opts?: SubmitOpts;
}): SendPlan {
  const body = text.trim();
  if (!body || opts?.english) return { kind: "original" };
  if (detecting) return { kind: "wait" };
  if (failed) return { kind: "detect-failed" };
  if (!target) return { kind: "original" };
  if (body.length > TRANSLATE_MAX) return { kind: "blocked", why: "too-long" };
  return { kind: "translate", target };
}


export async function translateDocRuns(markup: string, translate: (texts: string[]) => Promise<string[]>): Promise<string> {
  const doc = parseOfHtml(markup);
  const runs = doc.flat().filter((run) => "text" in run).filter((run) => run.text.trim());
  const translated = await translate(runs.map((run) => run.text));
  runs.forEach((run, index) => { run.text = translated[index]; });
  return ofDocToHtml(doc);
}
