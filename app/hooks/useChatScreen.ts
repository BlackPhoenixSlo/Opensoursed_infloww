import { useQueryClient, type QueryClient, type QueryKey, type QueryState } from "@tanstack/react-query";
import { useMemo, useRef } from "react";

import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { APPLIED_SETTINGS_KEY } from "@/lib/appliedSettings";
import { preloadImg } from "@/lib/imgBlobs";
import { proxyImage } from "@/lib/mediaUrl";
import { CHAT_THUMB_FIT, chatThumbWidth } from "@/lib/ofMedia";
import { prefetchScreenBundle } from "@/lib/relay";
import { useScreen } from "@/lib/screenBundle";
import { CHAT_LACKS, screenKey, type ChatLack, type Screen } from "@/lib/screenKey";
import { SENSITIVE_WORDS_KEY } from "@/lib/sensitiveWords";
import { resolveShareToken } from "@/lib/shareToken";

const LISTS: Record<ChatLack, [(accountId: string, principal: string) => QueryKey, number]> = {
  savedReplies: [(a) => ["saved-replies", a], 5 * 60_000],
  sensitiveWords: [(a) => [...SENSITIVE_WORDS_KEY, a], 60_000],
  settings: [(a, p) => [...APPLIED_SETTINGS_KEY, p, a], 60_000],
};

export function chatLacks(
  state: (key: QueryKey) => Pick<QueryState, "data" | "dataUpdatedAt" | "isInvalidated"> | undefined,
  accountId: string, principal: string, now: number,
): ChatLack[] {
  return CHAT_LACKS.filter((lack) => {
    const [key, stale] = LISTS[lack];
    const s = state(key(accountId, principal));
    return !s || s.data === undefined || s.isInvalidated || now - s.dataUpdatedAt > stale;
  });
}

export function buildChatScreen(qc: QueryClient, accountId: string, principal: string, fanId: number | string): Screen | null {
  if (!accountId || fanId == null || resolveShareToken()) return null;
  return {
    kind: "chat",
    accountId,
    fanId: String(fanId),
    lacks: chatLacks((k) => qc.getQueryState(k), accountId, principal, Date.now()),
  };
}

function prefetchScreen(screen: Screen, accountId: string): void {
  void prefetchScreenBundle(screen).then((b) => {
    const thumbs = (b as { thumbs?: unknown } | null)?.thumbs;
    if (!Array.isArray(thumbs)) return;
    const w = chatThumbWidth();
    for (const u of thumbs) if (typeof u === "string") preloadImg(proxyImage(u, accountId, null, w, CHAT_THUMB_FIT));
  });
}

export function prefetchChatScreen(qc: QueryClient, accountId: string, principal: string, fanId: number | string): void {
  if (typeof window === "undefined") return;
  const screen = buildChatScreen(qc, accountId, principal, fanId);
  if (screen) prefetchScreen(screen, accountId);
}

export function useChatScreen(accountId: string | null, fanId: number | string | null): void {
  const qc = useQueryClient();
  const principal = usePrincipalId();
  const thread = accountId && fanId != null ? `${accountId}|${fanId}` : null;
  const screen = useMemo<Screen | null>(() => (accountId && fanId != null ? buildChatScreen(qc, accountId, principal, fanId) : null),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  [thread]);
  const started = useRef<string | null>(null);
  if (screen && accountId && typeof window !== "undefined" && started.current !== screenKey(screen)) {
    started.current = screenKey(screen);
    prefetchScreen(screen, accountId);
  }
  useScreen(screen);
}
