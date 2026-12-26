import type { QueryClient } from "@tanstack/react-query";

export const MIRROR = "of-mirror-data";

export function mirrorKey(accountId: string | null, path?: string) {
  return path === undefined ? [MIRROR, accountId] : [MIRROR, accountId, path];
}

export function afterChatWrite(qc: QueryClient, accountId: string | null) {
  return Promise.all([qc.invalidateQueries({ queryKey: mirrorKey(accountId) }), qc.invalidateQueries({ queryKey: ["chats"] })]);
}

export function afterProfileWrite(qc: QueryClient, accountId: string | null) {
  return Promise.all([qc.invalidateQueries({ queryKey: ["of-me", accountId] }), qc.invalidateQueries({ queryKey: ["of-settings"] })]);
}
