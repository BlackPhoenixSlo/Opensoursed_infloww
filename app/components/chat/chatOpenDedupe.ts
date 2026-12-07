import type { QueryClient } from "@tanstack/react-query";

const CHAT_MEMO_CAP = 200;
const MESSAGE_MEMO_CAP = 1_000;
const memos = new WeakMap<QueryClient, Map<string, BackfillMemo>>();

export const chatKey = (accountId: string, fanId: number | string) => JSON.stringify([accountId, fanId]);

type BackfillMemo = { seen: Set<string>; pending?: Promise<void> };

export function backfillMemo(qc: QueryClient, key: string, cap = CHAT_MEMO_CAP): BackfillMemo {
  let store = memos.get(qc);
  if (!store) {
    store = new Map();
    memos.set(qc, store);
  }
  const memo = store.get(key) ?? { seen: new Set<string>() };
  store.delete(key);
  store.set(key, memo);
  while (store.size > cap) store.delete(store.keys().next().value!);
  return memo;
}

export function recordBackfilled(seen: Set<string>, keys: readonly string[], cap = MESSAGE_MEMO_CAP): void {
  for (const key of keys) seen.add(key);
  while (seen.size > cap) seen.delete(seen.values().next().value!);
}
