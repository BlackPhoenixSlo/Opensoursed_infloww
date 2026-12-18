"use client";


import { useCallback, useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useRosterRef } from "@/hooks/useAccountRow";
import { usePlatformAccounts } from "@/hooks/useAccounts";
import { useRosterCountActions } from "@/hooks/useRosterCounts";
import { lazyModule } from "@/lib/lazyModule";

export const HOVER_INTENT_MS = 250;

export const chatListMod = lazyModule(() => import("@/hooks/useChatList"));

const warming = new Map<string, Promise<void>>();

export function coalesceWarmUp(id: string, run: () => Promise<void>): Promise<void> {
  const had = warming.get(id);
  if (had) return had;
  const p = run().catch(() => {}).finally(() => warming.delete(id));
  warming.set(id, p);
  return p;
}

export async function settleWarmUps(): Promise<void> {
  while (warming.size) await Promise.allSettled([...warming.values()]);
}

export function useCreatorWarmUp() {
  const { refreshOne } = useRosterCountActions();
  const qc = useQueryClient();
  const roster = useRosterRef();
  const accounts = usePlatformAccounts();

  const warm = useCallback(
    (accountId: string) => {
      const account = accounts.find((a) => a.id === accountId);
      void chatListMod.preload().then((m) => m.prefetchModelChatList(qc, roster, accountId)).catch(() => {});
      void coalesceWarmUp(`model:${accountId}`, () =>
        refreshOne(accountId).then(async () => {
          if (account) await (await chatListMod.preload()).refreshChatHead(qc, roster, { kind: "model", accountId }, [account]);
        }));
    },
    [refreshOne, qc, roster, accounts],
  );

  const hoverTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clearHover = useCallback(() => {
    if (hoverTimerRef.current) {
      clearTimeout(hoverTimerRef.current);
      hoverTimerRef.current = null;
    }
  }, []);
  const hoverThen = useCallback(
    (fn: () => void) => {
      clearHover();
      hoverTimerRef.current = setTimeout(fn, HOVER_INTENT_MS);
    },
    [clearHover],
  );
  useEffect(() => clearHover, [clearHover]);

  return { warm, hoverThen, clearHover };
}
