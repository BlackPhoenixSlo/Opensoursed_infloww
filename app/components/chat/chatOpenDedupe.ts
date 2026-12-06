export const FAN_SYNC_TTL_MS = 10 * 60_000;
export const CHAT_MEMO_CAP = 200;

export const chatKey = (accountId: string, fanId: number | string) => `${accountId}:${fanId}`;

function touch<V>(map: Map<string, V>, key: string, value: V, cap: number): V {
  map.delete(key);
  map.set(key, value);
  while (map.size > cap) map.delete(map.keys().next().value as string);
  return value;
}

export function shouldSync(syncedAt: ReadonlyMap<string, number>, key: string, now: number): boolean {
  const at = syncedAt.get(key);
  return at === undefined || now - at >= FAN_SYNC_TTL_MS;
}

export function recordSync(syncedAt: Map<string, number>, key: string, now: number, cap = CHAT_MEMO_CAP): void {
  touch(syncedAt, key, now, cap);
}

export function backfillSeen(store: Map<string, Set<string>>, key: string, cap = CHAT_MEMO_CAP): Set<string> {
  return touch(store, key, store.get(key) ?? new Set<string>(), cap);
}

export const fanSyncAt = new Map<string, number>();
export const backfilledByChat = new Map<string, Set<string>>();

export function resetChatOpenDedupe(): void {
  fanSyncAt.clear();
  backfilledByChat.clear();
}
