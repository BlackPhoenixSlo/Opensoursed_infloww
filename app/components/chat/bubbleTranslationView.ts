import type { BubbleTranslation } from "@/hooks/useTranslations";

import { TRANSLATE_MAX } from "./outboundSend";

export function translationHintForSide(side: "left" | "right", fanLanguage: string | null): string | null {
  return side === "left" ? fanLanguage : null;
}

export type BubbleTranslationView =
  | { kind: "off" | "pending" | "failed" | "same" }
  | { kind: "shown"; text: string; partial: boolean };

export function bubbleTranslationView(
  enabled: boolean, original: string, entry: BubbleTranslation | null | undefined, target: string,
): BubbleTranslationView {
  if (!enabled || !original) return { kind: "off" };
  if (entry === undefined) return { kind: "pending" };
  if (!entry?.text) return { kind: "failed" };
  if (entry.lang.split("-")[0] === target || entry.text.trim().toLowerCase() === original.trim().toLowerCase()) {
    return { kind: "same" };
  }
  return { kind: "shown", text: entry.text, partial: original.trim().length > TRANSLATE_MAX };
}
