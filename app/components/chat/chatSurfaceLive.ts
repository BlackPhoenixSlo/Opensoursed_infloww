import type { QueryClient } from "@tanstack/react-query";

import { freshestFirst } from "@/hooks/useFanSpend";
import { sameUserId, type FanId } from "@/lib/fanId";
import type { OFChatItem } from "@/lib/relay";

type Page = { rows: OFChatItem[]; hasMore: boolean; askedSeq?: number; askedAt?: number };
type Infinite = { pages: Page[]; pageParams: unknown[] };

export function chatsKeyCoversAccount(key: readonly unknown[], accountId: string): boolean {
  if (!Array.isArray(key) || key[0] !== "chats") return false;
  if ((key[1] === "model" || key[1] === "all") && typeof key[2] === "string" && key[2]) {
    return key[2].split(",").includes(accountId);
  }
  return true;
}

export function chatsKeyCoversAnyAccount(key: readonly unknown[], accounts: ReadonlySet<string>): boolean {
  if (!Array.isArray(key) || key[0] !== "chats") return false;
  if ((key[1] === "model" || key[1] === "all") && typeof key[2] === "string" && key[2]) {
    for (const token of key[2].split(",")) {
      if (accounts.has(token)) return true;
    }
    return false;
  }
  return true;
}

export function findLiveChat(
  qc: QueryClient,
  accountId: string,
  fanId: FanId,
): OFChatItem | null {
  let best: OFChatItem | null = null;
  let bestSeq = -Infinity;
  let bestAt = -Infinity;
  for (const q of freshestFirst(qc, ["chats"])) {
    if (!chatsKeyCoversAccount(q.queryKey, accountId)) continue;
    const data = q.state.data as Infinite | undefined;
    if (!data?.pages) continue;
    const qAt = q.state.dataUpdatedAt;
    for (const p of data.pages) {
      for (const c of p.rows) {
        if ((c.__accountId ?? "") !== accountId || !sameUserId(c.withUser.id, fanId)) continue;
        const seq = p.askedSeq ?? -Infinity;
        const at = p.askedAt ?? qAt;
        const better = best === null
          || (seq !== -Infinity && bestSeq !== -Infinity ? seq > bestSeq : at > bestAt);
        if (better) {
          best = c;
          bestSeq = seq;
          bestAt = at;
        }
        break;
      }
    }
  }
  return best;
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
    const aFrom = a.lastMessage?.fromUser?.id;
    const bFrom = b.lastMessage?.fromUser?.id;
    if ((aFrom != null || bFrom != null) && !sameUserId(aFrom, bFrom)) return false;
    if (a.lastMessage?.mediaCount !== b.lastMessage?.mediaCount) return false;
    if (a.lastMessage?.price !== b.lastMessage?.price) return false;
    if (Boolean(a.lastMessage?.isTip) !== Boolean(b.lastMessage?.isTip)) return false;
    if (a.lastMessage?.isFree !== b.lastMessage?.isFree) return false;
  }
  return true;
}
