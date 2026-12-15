import type { AttributionEntry } from "@/hooks/useChatAttribution";
import { fmtAgo } from "@/lib/format";
import type { OFMessage } from "@/lib/relayTypes";
import { ofPlainText } from "@/lib/ofRichText";

import { resolveSide } from "./messageListParts";

export interface PriorSend {
  text: string;
  at: string;
  by: string | null;
}

export const MIN_WORDS = 4;

const TRAILING = /[\s\p{P}\p{S}\p{Extended_Pictographic}\p{Emoji_Modifier}‍️]+$/u;

export function normalize(text: string): string {
  return ofPlainText(text).toLowerCase().replace(/\s+/g, " ").trim().replace(TRAILING, "");
}

export function isLongEnough(normalized: string): boolean {
  return normalized.split(" ").filter((w) => /[\p{L}\p{N}]/u.test(w)).length >= MIN_WORDS;
}

export function findPriorSend(
  text: string,
  messages: readonly OFMessage[],
  ownerUserId: number | string | null,
  attribution: Record<string, AttributionEntry> | null,
): PriorSend | null {
  const want = normalize(text);
  if (!isLongEnough(want)) return null;
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    const flags = m as { _isFutureScheduled?: boolean };
    if ((m._failed && !m._failedUncertain) || flags._isFutureScheduled || resolveSide(m, ownerUserId) !== "right") continue;
    const entry = attribution?.[String(m.id)];
    if (entry?.unsent_at) continue;
    if (!m.text || normalize(m.text) !== want) continue;
    return { text: ofPlainText(m.text).trim(), at: m.createdAt, by: entry?.display_name || entry?.sender_name || null };
  }
  return null;
}

export function priorSendMeta(prior: PriorSend, now = Date.now()): string {
  return [fmtAgo(prior.at, now), prior.by && `by ${prior.by}`].filter(Boolean).join(" ");
}

export function priorSendQuestion(prior: PriorSend): string {
  return `Sent "${prior.text}"\nSend again?`;
}
