"use client";


import { useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useScope } from "@/contexts/ScopeContext";
import { usePlatformAccounts } from "@/hooks/useAccounts";
import { useRosterRef } from "@/hooks/useAccountRow";
import { chatListMod, coalesceWarmUp } from "@/hooks/useCreatorWarmUp";
import { useRosterCountActions } from "@/hooks/useRosterCounts";
import { CREATOR_POOL, settlePool } from "@/lib/settlePool";

export function usePickAllModels() {
  const accounts = usePlatformAccounts();
  const { refreshOne } = useRosterCountActions();
  const { setScope } = useScope();
  const qc = useQueryClient();
  const roster = useRosterRef();

  const warmAll = useCallback(() => {
    const ids = accounts.map((a) => a.id);
    void coalesceWarmUp(`all:${[...ids].sort().join(",")}`, () =>
      settlePool(accounts, CREATOR_POOL, (a) => refreshOne(a.id))
        .then(async () => (await chatListMod.preload()).refreshChatHead(qc, roster, { kind: "all" }, accounts)));
  }, [accounts, refreshOne, qc, roster]);

  const pickAll = useCallback(() => {
    setScope({ kind: "all" });
    warmAll();
  }, [setScope, warmAll]);

  return { pickAll, warmAll };
}
