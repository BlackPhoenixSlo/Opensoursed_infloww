import { lastMessageFromFan, sameUserId, type FanId } from "@/lib/fanId";
import type { OFChatItem } from "@/lib/relay";

export const isUnreadChat = (c: OFChatItem) => !!c.hasUnread || (c.unreadMessagesCount ?? 0) > 0;

export const excludedFromBadges = (c: OFChatItem) => !!c.withUser?.badgeExcluded;

export const countsAsUnread = (c: OFChatItem) =>
  isUnreadChat(c) && !c.isMutedNotifications && !excludedFromBadges(c);

export const owesReply = (c: OFChatItem, accountId: string | null | undefined) =>
  !isUnreadChat(c) && lastMessageFromFan(c, accountId) && c.isMutedNotifications !== true && !excludedFromBadges(c);

export type OpenChat = { accountId: string; fanId: FanId };

export type UnreadTarget = OpenChat & { chat: OFChatItem };

export function* unreadTargets(rows: readonly OFChatItem[]): Generator<UnreadTarget> {
  for (const c of rows) {
    const accountId = c.__accountId;
    if (!accountId || c.withUser?.id == null || !isUnreadChat(c) || excludedFromBadges(c)) continue;
    yield { accountId, fanId: c.withUser.id, chat: c };
  }
}

export function nextUnread(rows: readonly OFChatItem[], open: OpenChat | null): UnreadTarget | null {
  for (const t of unreadTargets(rows)) {
    if (open && t.accountId === open.accountId && sameUserId(t.fanId, open.fanId)) continue;
    return t;
  }
  return null;
}
