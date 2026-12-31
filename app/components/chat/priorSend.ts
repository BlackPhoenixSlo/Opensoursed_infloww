import type { AttributionEntry } from "@/hooks/useChatAttribution";
import { relayNow } from "@/lib/ageClock";
import { fmtAgo } from "@/lib/format";
import type { OFMessage } from "@/lib/relayTypes";
import { ofPlainText } from "@/lib/ofRichText";

import { resolveSide } from "./messageListParts";

export type PriorSendStatus = "sent" | "uncertain" | "sending";

export interface PriorSend {
  text: string;
  at: string;
  by: string | null;
  status: PriorSendStatus;
}

export const MIN_WORDS = 4;

const TRAILING = /[\s\p{P}\p{S}\p{Extended_Pictographic}\p{Emoji_Modifier}‍️]+$/u;
const NO_SPACE_SCRIPT = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}]/u;
const wordSegmenter = typeof Intl !== "undefined" && typeof Intl.Segmenter === "function"
  ? new Intl.Segmenter(undefined, { granularity: "word" })
  : null;

export function normalize(text: string): string {
  return ofPlainText(text).toLowerCase().replace(/\s+/g, " ").trim().replace(TRAILING, "");
}

export function isLongEnough(normalized: string): boolean {
  if (wordSegmenter && NO_SPACE_SCRIPT.test(normalized)) {
    let n = 0;
    for (const seg of wordSegmenter.segment(normalized)) {
      if (seg.isWordLike && ++n >= MIN_WORDS) return true;
    }
    return false;
  }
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
    const status: PriorSendStatus = m._failedUncertain ? "uncertain"
      : (m._uploading || m._queued || m._pending) ? "sending"
      : "sent";
    return { text: ofPlainText(m.text).trim(), at: m.createdAt, by: entry?.display_name || entry?.sender_name || null, status };
  }
  return null;
}

export function priorSendLabel(prior: Pick<PriorSend, "status">): string {
  if (prior.status === "uncertain") return "May have been sent";
  if (prior.status === "sending") return "Sending";
  return "Sent";
}

export function priorSendMeta(prior: PriorSend, now = relayNow()): string {
  return [fmtAgo(prior.at, now), prior.by && `by ${prior.by}`].filter(Boolean).join(" ");
}

export function priorSendQuestion(prior: PriorSend): string {
  return `${priorSendLabel(prior)} "${prior.text}"\nSend again?`;
}
