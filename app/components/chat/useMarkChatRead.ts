"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";

import type { SendStatus } from "@/hooks/useSendMessage";
import { flipCachedReadState, optimisticRead } from "@/hooks/useAccountStateEvents";
import { useAccountPlatform } from "@/hooks/useCan";
import { rosterHasRow, useRosterRef, waitAccountRow } from "@/hooks/useAccountRow";
import { canAccount, platformRow } from "@/lib/platform";
import { relayNow } from "@/lib/ageClock";
import {
  patchChatCaches, patchFanRows,
} from "@/lib/chatsCache";
import { relay, type OFChatItem } from "@/lib/relay";
import type { FanId } from "@/lib/fanId";

export function patchCachedChat(
  qc: ReturnType<typeof useQueryClient>, accountId: string, fanId: FanId, patch: Partial<OFChatItem>,
) {
  patchChatCaches(qc, accountId, (data) => patchFanRows(data, accountId, fanId, patch));
}

type Optimistic = ReturnType<typeof optimisticRead>;
type Mark = { accountId: string; fanId: FanId; optimistic: Optimistic };
type QC = ReturnType<typeof useQueryClient>;

function markLocal(qc: QC, accountId: string, fanId: FanId): Mark {
  const optimistic = optimisticRead(qc, accountId, fanId);
  relay
    .post(`/admin/messages/${accountId}/${fanId}/mark-read`, undefined)
    .catch((err) => console.warn("[mark-read local] failed", err));
  return { accountId, fanId, optimistic };
}

function putBackDot(qc: QC, { accountId, fanId, optimistic }: Mark): void {
  if (optimistic.current() && optimistic.wasUnread) {
    flipCachedReadState(qc, accountId, { fanId, unread: true, at: relayNow() }, { own: true });
  }
}

function markPlatform(qc: QC, m: Mark): void {
  relay
    .post(`/api/of/v2/chats/${m.fanId}/mark-as-read`, undefined, { accountId: m.accountId })
    .catch((err) => {
      // OF refused the write (relay 502): put back the dot, unless the row was already read.
      console.warn("[mark-as-read] failed", err);
      putBackDot(qc, m);
    });
}

export const MARK_MAX_AGE_MS = 60_000;
const PLATFORM_DEFER_MAX_MS = 400;
const marksAwaitingRoster = new WeakMap<QC, Map<string, Mark>>();
function queueOf(qc: QC): Map<string, Mark> {
  let q = marksAwaitingRoster.get(qc);
  if (!q) marksAwaitingRoster.set(qc, (q = new Map()));
  return q;
}

export function useMarkChatRead({ accountId, fanId, markRead, platformReady, held = false }: {
  accountId: string;
  fanId: FanId;
  markRead: "onOpen" | "afterFirstSend";
  platformReady: boolean;
  held?: boolean;
}) {
  const qc = useQueryClient();
  const roster = useRosterRef();
  const platformReadyRef = useRef(platformReady);
  const pendingPlatformRef = useRef<(() => void) | null>(null);

  const flushPlatform = useCallback((key: string) => {
    void waitAccountRow(qc, roster, accountId, rosterHasRow, MARK_MAX_AGE_MS).then((row) => {
      const queue = queueOf(qc);
      const m = queue.get(key);
      queue.delete(key);
      if (!m) return;
      if (!row) console.warn("[mark-as-read] no roster row in time; platform mark skipped", accountId);
      else if (canAccount(row, "mark_read")) markPlatform(qc, m);
    });
  }, [qc, roster, accountId]);

  const mark = useCallback(() => {
    const queue = queueOf(qc);
    const key = `${accountId}:${fanId}`;
    const waiting = queue.has(key);
    queue.set(key, markLocal(qc, accountId, fanId));
    if (waiting) return;
    if (platformReadyRef.current) {
      flushPlatform(key);
      return;
    }
    let fired = false;
    const go = () => {
      if (fired) return;
      fired = true;
      window.clearTimeout(timer);
      if (pendingPlatformRef.current === go) pendingPlatformRef.current = null;
      flushPlatform(key);
    };
    const timer = window.setTimeout(go, PLATFORM_DEFER_MAX_MS);
    pendingPlatformRef.current = go;
  }, [qc, accountId, fanId, flushPlatform]);

  useEffect(() => {
    platformReadyRef.current = platformReady;
    if (platformReady) pendingPlatformRef.current?.();
  }, [platformReady]);

  useEffect(() => () => { pendingPlatformRef.current?.(); }, [accountId, fanId]);

  const openKey = useRef<string | null>(null);
  useEffect(() => {
    if (markRead !== "onOpen" || held) return;
    const key = `${accountId}:${fanId}`;
    // StrictMode re-runs this effect: one pair per open.
    if (openKey.current === key) return;
    openKey.current = key;
    // Local marker fires even when OF thinks it read (not gated on hasUnread); the OF marker fires on every open, a warm page can be stale.
    mark();
  }, [markRead, accountId, fanId, mark, held]);

  const markedRef = useRef(markRead === "onOpen");
  const row = platformRow(useAccountPlatform(accountId));
  return useCallback((status: SendStatus) => {
    if (status !== "sent" || markedRef.current || !row) return;
    markedRef.current = true;
    if (!row.sendReadsChat) mark();
  }, [mark, row]);
}
