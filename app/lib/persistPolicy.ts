import type { DehydrateOptions, Query } from "@tanstack/react-query";

import type { OFChatItem } from "@/lib/relay";

export const PER_QUERY_MAX_IDLE_MS = 24 * 60 * 60 * 1000;
export const PERSIST_MAX_CHAT_ROWS = 50;

// Only small cold-boot/chrome keys: threads, fans, vault and media reload from the relay's SQLite in ms.
// Answers depending on who is signed in carry the principal in their key: a stale tab of the previous login cannot write into the next login's entry
const PERSIST_KEYS: ReadonlyArray<readonly string[]> = [
  ["chats"],
  ["chat-folders"],
  ["of-me"],
  ["of-profile"],
  ["templates"],
  ["saved-replies"],
  ["employees"],
  ["accounts"],
  ["chatter"],
  ["applied-settings"],
  ["dashboard", "revenue-by-kind"],
  ["dashboard", "revenue-reversed-by-kind"],
  ["of-sub-counts"],
  ["of-new-fans"],
  ["of-notif-count"],
];

export function shouldPersistKey(queryKey: readonly unknown[]): boolean {
  return PERSIST_KEYS.some((p) => p.every((seg, i) => queryKey[i] === seg));
}

type UsedAt = (q: { queryHash: string; state: { dataUpdatedAt: number } }) => number;

type Preview = NonNullable<OFChatItem["lastMessage"]>;
type ChatsData = { pages: Array<{ rows?: OFChatItem[] }>; pageParams?: unknown[] };

function previewWithoutSendState(lm: Preview): Preview {
  const { _tempId: _t, _sendState, ...rest } = lm;
  if (_sendState === "uncertain") return { ...rest, id: 0, text: "", mediaCount: 0, price: 0, isFree: true, _sendState };
  return _sendState === "failed" ? { ...rest, _sendState } : rest;
}

const pending = (r: OFChatItem) => r.lastMessage?._tempId != null || r.lastMessage?._sendState === "pending" || r.lastMessage?._sendState === "uncertain";

function chatsForSnapshot(data: ChatsData): ChatsData {
  const page = data.pages[0];
  const rows = page?.rows?.slice(0, PERSIST_MAX_CHAT_ROWS);
  return {
    ...data,
    pages: page ? [{ ...page, rows: rows?.map((r) => (pending(r) ? { ...r, lastMessage: previewWithoutSendState(r.lastMessage!) } : r)) }] : [],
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
