import type { DehydrateOptions, Query } from "@tanstack/react-query";

import { ANON_PRINCIPAL } from "@/lib/principalKey";
import type { OFChatItem } from "@/lib/relay";

export const PER_QUERY_MAX_IDLE_MS = 24 * 60 * 60 * 1000;
export const PERSIST_MAX_CHAT_ROWS = 25;
const MAX_PREVIEW_TEXT_CHARS = 240;

// Only small cold-boot/chrome keys: threads, fans, vault and media reload from the relay's SQLite in ms.
// Answers depending on who is signed in carry the principal in their key: a stale tab of the previous login cannot write into the next login's entry
const PERSIST_KEYS: ReadonlyArray<readonly string[]> = [
  ["chats"],
  ["templates"],
  ["employees"],
  ["accounts"],
  ["chatter"],
  ["applied-settings"],
  ["dashboard", "revenue-by-kind"],
  ["dashboard", "revenue-reversed-by-kind"],
  ["dashboard", "per-employee"],
  ["stats", "referrals"],
];

export function shouldPersistKey(queryKey: readonly unknown[]): boolean {
  if (!PERSIST_KEYS.some((p) => p.every((seg, i) => queryKey[i] === seg))) return false;
  if (queryKey.includes(ANON_PRINCIPAL)) return false;
  if (queryKey[0] === "chats") {
    return queryKey[3] == null && queryKey[4] == null && !queryKey[5];
  }
  if (queryKey[0] === "stats" && queryKey[1] === "referrals") {
    return queryKey[5] === null;
  }
  return true;
}

type UsedAt = (q: { queryHash: string; state: { dataUpdatedAt: number } }) => number;

type Preview = NonNullable<OFChatItem["lastMessage"]>;
type ChatsData = { pages: Array<{ rows?: OFChatItem[]; truncated?: boolean }>; pageParams?: unknown[] };

function defined<T extends Record<string, unknown>>(obj: T): T {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(obj)) if (v !== undefined) out[k] = v;
  return out as T;
}

function slimWithUser(u: OFChatItem["withUser"]): OFChatItem["withUser"] {
  return defined({
    id: u.id,
    name: u.name,
    displayName: u.displayName,
    customNickname: u.customNickname,
    username: u.username,
    avatar: u.avatar,
    isVerified: u.isVerified,
    autoRenewOff: u.autoRenewOff,
    badgeExcluded: u.badgeExcluded,
    notice: u.notice,
    isRestricted: u.isRestricted,
    isBlocked: u.isBlocked,
    lastSeen: (u as { lastSeen?: string | null }).lastSeen,
    needsHuman: u.needsHuman,
    localEnriched: u.localEnriched,
  }) as OFChatItem["withUser"];
}

function previewWithoutSendState(lm: Preview): Preview {
  const { _tempId: _t, _sendState, _queued, ...rest } = lm;
  if (_sendState === "uncertain") return { ...rest, id: 0, text: "", mediaCount: 0, price: 0, isFree: true, _sendState };
  if (_queued) return { ...rest, _sendState: "failed" };
  return _sendState === "failed" ? { ...rest, _sendState } : rest;
}

const pending = (r: OFChatItem) => r.lastMessage?._tempId != null || r.lastMessage?._sendState === "pending" || r.lastMessage?._sendState === "uncertain" || !!r.lastMessage?._queued;

function slimLastMessage(raw: Preview): Preview {
  const text = typeof raw.text === "string" && raw.text.length > MAX_PREVIEW_TEXT_CHARS
    ? raw.text.slice(0, MAX_PREVIEW_TEXT_CHARS)
    : raw.text;
  return defined({
    id: raw.id,
    text,
    fromUser: raw.fromUser ? defined({ id: raw.fromUser.id, name: raw.fromUser.name }) : undefined,
    createdAt: raw.createdAt,
    mediaCount: raw.mediaCount,
    isFree: raw.isFree,
    price: raw.price,
    isTip: raw.isTip,
    lockedText: raw.lockedText,
    isOpened: raw.isOpened,
    _sendState: raw._sendState,
  }) as Preview;
}

function slimChatRow(r: OFChatItem): OFChatItem {
  const lm = r.lastMessage ? slimLastMessage(pending(r) ? previewWithoutSendState(r.lastMessage) : r.lastMessage) : undefined;
  return defined({
    id: r.id,
    withUser: slimWithUser(r.withUser),
    lastMessage: lm,
    hasUnread: r.hasUnread,
    unreadMessagesCount: r.unreadMessagesCount,
    lastReadMessageId: r.lastReadMessageId,
    isOnline: r.isOnline,
    canSendMessage: r.canSendMessage,
    canNotSendReason: r.canNotSendReason,
    isMutedNotifications: r.isMutedNotifications,
    canGoToProfile: r.canGoToProfile,
    hasUnreadTips: r.hasUnreadTips,
    countPinnedMessages: r.countPinnedMessages,
    __accountId: r.__accountId,
  }) as OFChatItem;
}

function chatsForSnapshot(data: ChatsData): ChatsData {
  const page = data.pages[0];
  if (!page) return { ...data, pages: [], pageParams: data.pageParams?.slice(0, 1) };
  const truncated = Boolean(page.truncated) || (page.rows?.length ?? 0) > PERSIST_MAX_CHAT_ROWS;
  const rows = page.rows?.slice(0, PERSIST_MAX_CHAT_ROWS);
  return {
    ...data,
    pages: [{ ...page, rows: rows?.map(slimChatRow), ...(truncated ? { truncated: true } : {}) }],
    pageParams: data.pageParams?.slice(0, 1),
  };
}

const isChatsData = (data: unknown): data is ChatsData => Array.isArray((data as ChatsData | null)?.pages);

export function snapshotOptions(usedAt: UsedAt, now: number = Date.now()): DehydrateOptions {
  return {
    shouldDehydrateQuery: (q: Query) =>
      q.state.status === "success"
      && shouldPersistKey(q.queryKey)
      && q.meta?.persist !== false
      && now - usedAt(q) < PER_QUERY_MAX_IDLE_MS,
    serializeData: <T>(data: T): T => (isChatsData(data) ? (chatsForSnapshot(data) as T) : data),
  };
}
