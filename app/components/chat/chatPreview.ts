import type { OFChatItem, OFMessage } from "@/lib/relay";
import { ofPlainText } from "@/lib/ofRichText";

export function chatPreview(chat: OFChatItem | null | undefined): OFMessage | null {
  const m = chat?.lastMessage;
  if (!m?.fromUser || !m.createdAt || m._tempId != null) return null;
  if ((m.mediaCount ?? 0) > 0 || (m.price ?? 0) > 0 || m.isTip) return null;
  if (!m.text || !ofPlainText(m.text)) return null;
  return { id: m.id, text: m.text, fromUser: m.fromUser, createdAt: m.createdAt, isFree: m.isFree, media: [] };
}
