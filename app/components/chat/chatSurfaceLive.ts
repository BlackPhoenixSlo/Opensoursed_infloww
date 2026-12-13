import type { QueryClient } from "@tanstack/react-query";

import { sameUserId, type FanId } from "@/lib/fanId";
import type { OFChatItem } from "@/lib/relay";

type Page = { rows: OFChatItem[]; hasMore: boolean };
type Infinite = { pages: Page[]; pageParams: unknown[] };

export function findLiveChat(
  qc: QueryClient,
  accountId: string,
  fanId: FanId,
): OFChatItem | null {
  for (const q of qc.getQueryCache().findAll({ queryKey: ["chats"] })) {
    const data = q.state.data as Infinite | undefined;
    if (!data?.pages) continue;
    for (const p of data.pages) {
      for (const c of p.rows) {
        if ((c.__accountId ?? "") === accountId && sameUserId(c.withUser.id, fanId)) {
          return c;
        }
      }
    }
  }
  return null;
}

export function sameChatSurfaceRow(
  a: OFChatItem | null,
  b: OFChatItem | null,
  needPreview: boolean,
): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  if ((a.__accountId ?? "") !== (b.__accountId ?? "")) return false;
  if (!sameUserId(a.withUser.id, b.withUser.id)) return false;
  if (a.lastReadMessageId !== b.lastReadMessageId) return false;
  if (a.countPinnedMessages !== b.countPinnedMessages) return false;
  if (a.canSendMessage !== b.canSendMessage) return false;
  if (a.canNotSendReason !== b.canNotSendReason) return false;
  if (a.withUser.username !== b.withUser.username) return false;
  if (a.withUser.name !== b.withUser.name) return false;
  if (a.withUser.displayName !== b.withUser.displayName) return false;
  if (a.withUser.customNickname !== b.withUser.customNickname) return false;
  if (a.withUser.notice !== b.withUser.notice) return false;
  if (needPreview) {
    if (a.lastMessage?.id !== b.lastMessage?.id) return false;
    if (a.lastMessage?.text !== b.lastMessage?.text) return false;
    if (a.lastMessage?.createdAt !== b.lastMessage?.createdAt) return false;
    if (a.lastMessage?._tempId !== b.lastMessage?._tempId) return false;
  }
  return true;
}
