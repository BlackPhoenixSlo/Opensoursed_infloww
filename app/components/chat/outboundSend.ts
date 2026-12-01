import { ofDocToHtml, parseOfHtml } from "@/lib/ofRichText";
import type { SendIntent } from "./composerDraft";

export const TRANSLATE_MAX = 3000;

export interface SubmitOpts {
  delayMinutes?: number;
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
  | { kind: "failed"; draft: string; opts: SubmitOpts; intent: SendIntent }
  | { kind: "too-long"; draft: string; opts: SubmitOpts };

export function autoTarget({ on, allowed, language }: {
  on: boolean; allowed: boolean; language: string | null;
}): string | null {
  return on && allowed && language && language !== "en" ? language : null;
}

export function sendPlan({ target, text, opts }: { target: string | null; text: string; opts?: SubmitOpts }): SendPlan {
  const body = text.trim();
  if (!target || !body || opts?.english) return { kind: "original" };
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
