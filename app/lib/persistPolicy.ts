import type { DehydrateOptions, Query, QueryCache, QueryClient } from "@tanstack/react-query";

import { THREAD_KEEP, trimThread } from "@/lib/threadCache";
import type { OFChatItem, OFMessage } from "@/lib/relay";

export const PER_QUERY_MAX_IDLE_MS = 7 * 24 * 60 * 60 * 1000;
// threads are most of the snapshot (~100KB each incl. media): keep only the most recently used
const PERSIST_MAX_THREADS = 30;
export const PERSIST_MAX_HEADS = 30;
export const HEAD_MAX_AGE_MS = 24 * 60 * 60 * 1000;

// Answers depending on who is signed in carry the principal in their key: a stale tab of the previous login cannot write into the next login's entry
const PERSIST_KEYS: ReadonlyArray<readonly string[]> = [
  ["chats"],
  ["chat-folders"],
  ["messages"],
  ["of-me"],
  ["of-user"],
  ["vault-lists"],
  ["vault-history"],
  ["wall-media"],
  ["templates"],
  ["saved-replies"],
  ["fan"],
  ["fan-spend"],
  ["fan-chat-media"],
  ["last-purchases"],
  ["employees"],
  ["accounts"],
  ["chatter"],
  ["applied-settings"],
  ["dashboard", "revenue-by-kind"],
  ["dashboard", "revenue-reversed-by-kind"],
  ["of-profile"],
  ["of-sub-counts"],
  ["of-new-fans"],
  ["of-notif-count"],
];

export function shouldPersistKey(queryKey: readonly unknown[]): boolean {
  return PERSIST_KEYS.some((p) => p.every((seg, i) => queryKey[i] === seg));
}

type SeedQuery = { state: { status: string; data: unknown; dataUpdatedAt: number } };
type UsedAt = (q: { queryHash: string; state: { dataUpdatedAt: number } }) => number;

function isPartialSeed(q: SeedQuery): boolean {
  return !!(q.state.data as { partial?: true } | undefined)?.partial;
}

function isLiveHead(q: SeedQuery, now: number): boolean {
  return q.state.status === "success" && isPartialSeed(q) && now - q.state.dataUpdatedAt < HEAD_MAX_AGE_MS;
}

const isHead = (m: unknown) => !!(m as OFMessage | null)?._head;

export function withoutHeads<T>(data: T): T {
  return Array.isArray(data) && data.some(isHead) ? (data.filter((m) => !isHead(m)) as T) : data;
}

const isOptimistic = (m: OFMessage) => typeof m?.id === "number" && m.id < 0;

function withoutSendState(list: OFMessage[]): OFMessage[] {
  if (!list.some((m) => m?._tempId != null || isOptimistic(m))) return list;
  return list.filter((m) => !isOptimistic(m)).map((m) => {
    if (m._tempId == null) return m;
    const { _tempId: _t, ...rest } = m;
    return rest;
  });
}

type Preview = NonNullable<OFChatItem["lastMessage"]>;
type ChatsData = { pages: Array<{ rows?: OFChatItem[] }> };

function previewWithoutSendState(lm: Preview): Preview {
  const { _tempId: _t, _sendState, ...rest } = lm;
  return _sendState === "failed" ? { ...rest, _sendState } : rest;
}

function chatsWithoutSendState(data: ChatsData): ChatsData {
  const pending = (r: OFChatItem) => r.lastMessage?._tempId != null || r.lastMessage?._sendState === "pending";
  if (!data.pages.some((p) => p.rows?.some(pending))) return data;
  return {
    ...data,
    pages: data.pages.map((p) => (p.rows?.some(pending)
      ? { ...p, rows: p.rows.map((r) => (pending(r) ? { ...r, lastMessage: previewWithoutSendState(r.lastMessage!) } : r)) }
      : p)),
  };
}

const isChatsData = (data: unknown): data is ChatsData => Array.isArray((data as ChatsData | null)?.pages);

function forSnapshot<T>(data: T): T {
  if (isChatsData(data)) return chatsWithoutSendState(data) as T;
  return Array.isArray(data) ? (withoutSendState(withoutHeads(data as OFMessage[])) as T) : data;
}

const headsOnly = (data: unknown) => Array.isArray(data) && data.length > 0 && data.every(isHead);

export function snapshotOptions(queryCache: QueryCache, usedAt: UsedAt, now: number = Date.now()): DehydrateOptions {
  const keptThreads = new Set(
    queryCache.findAll({ queryKey: ["messages"], predicate: (q) => q.state.status === "success" })
      .sort((a, b) => usedAt(b) - usedAt(a))
      .slice(0, PERSIST_MAX_THREADS)
      .map((q) => q.queryHash),
  );
  const keptHeads = new Set(
    queryCache.findAll({ queryKey: ["messages-local-seed"], predicate: (q) => isLiveHead(q, now) })
      .sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt)
      .slice(0, PERSIST_MAX_HEADS)
      .map((q) => q.queryHash),
  );
  return {
    shouldDehydrateQuery: (q: Query) => {
      if (q.state.status !== "success") return false;
      // A reload restores the chat list without re-reading page 0, so the inbox's thread heads must ride the snapshot too.
      if (q.queryKey[0] === "messages-local-seed") return keptHeads.has(q.queryHash);
      if (!shouldPersistKey(q.queryKey)) return false;
      if (q.meta?.persist === false) return false;
      if (q.queryKey[0] === "messages" && (!keptThreads.has(q.queryHash) || headsOnly(q.state.data))) return false;
      return now - usedAt(q) < PER_QUERY_MAX_IDLE_MS;
    },
    serializeData: forSnapshot,
  };
}

export function trimRestored(queryClient: QueryClient, now: number = Date.now()): void {
  const queryCache = queryClient.getQueryCache();
  for (const q of queryCache.findAll({ queryKey: ["messages-local-seed"] })) {
    if (isPartialSeed(q) && !isLiveHead(q, now)) queryCache.remove(q);
  }
  for (const q of queryCache.findAll({ queryKey: ["messages"] })) {
    const list = q.state.data;
    if (!Array.isArray(list)) continue;
    if (headsOnly(list)) {
      queryCache.remove(q);
      continue;
    }
    const next = trimThread(withoutSendState(withoutHeads(list as OFMessage[])), THREAD_KEEP);
    if (next !== list) queryClient.setQueryData(q.queryKey, next, { updatedAt: q.state.dataUpdatedAt });
  }
}
