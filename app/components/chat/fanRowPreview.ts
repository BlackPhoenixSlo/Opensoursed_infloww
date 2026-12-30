import type { OFChatItem } from "@/lib/relay";
import { ofPlainText, ofPreviewText } from "@/lib/ofRichText";
import { sameUserId } from "@/lib/fanId";

type LastMessage = NonNullable<OFChatItem["lastMessage"]>;

export const PREVIEW_MARKER_LABEL = {
  "🔒": "🔒 paid message (PPV)",
  "💰": "💰 tip",
  "📎": "📎 free media",
} as const;
type Marker = keyof typeof PREVIEW_MARKER_LABEL;

// Not lockedText: OF sets it on free texts too; /chats lastMessage has no price, so isFree === false is the PPV signal.
export function isPaidMessage(lm: LastMessage): boolean {
  return lm.isFree === false || (lm.price ?? 0) > 0;
}

function marker(lm: LastMessage): Marker | null {
  if (lm.isTip) return "💰";
  if (isPaidMessage(lm)) return "🔒";
  if (!lm.text && lm.mediaCount) return "📎";
  return null;
}

export function previewText(c: OFChatItem, plain?: string): string {
  const lm = c.lastMessage;
  if (!lm) return "";
  // Same sameUserId compare as the awaiting-reply dot, or the two disagree on Fansly rows.
  const mine = sameUserId(lm.fromUser?.id, c.__accountId);
  const prefix = !mine ? "" : lm._sendState === "failed" ? "not sent: " : lm._sendState === "uncertain" ? "not confirmed: " : "you: ";
  const m = marker(lm);
  const mk = m ? `${m} ` : "";
  if (lm.text) return prefix + mk + (plain !== undefined ? plain.replace(/\s+/g, " ") : ofPreviewText(lm.text));
  if (lm.mediaCount) return `${prefix}${mk}${lm.mediaCount} media`;
  return (prefix + mk).trim();
}

export function fanRowPreview(
  c: OFChatItem, s: { typing: boolean; draft: string; selected: boolean },
): { text: string; title?: string; typing?: true } {
  if (s.typing) return { text: "is typing…", typing: true };
  if (s.draft && !s.selected) return { text: `[Draft] ${s.draft}`, title: s.draft };
  const lm = c.lastMessage;
  const m = lm ? marker(lm) : null;
  const full = lm?.text ? ofPlainText(lm.text) : "";
  const title = [m ? PREVIEW_MARKER_LABEL[m] : "", full].filter(Boolean).join("\n") || undefined;
  return { text: previewText(c, full), title };
}
