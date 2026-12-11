"use client";


import { useQuery } from "@tanstack/react-query";

import { internalFoldersQuery } from "@/hooks/useInternalFolders";
import { useOfFoldersMirror } from "@/hooks/useVaultCacheRead";

export interface SellFolder { ref: string; name: string; count: number }

export function useSellFolders(accountId: string) {
  const internalQ = useQuery(internalFoldersQuery(accountId));
  const ofQ = useOfFoldersMirror(accountId, true);
  const vault: SellFolder[] = (internalQ.data?.list ?? []).map((f) => ({ ref: `vf:${f.id}`, name: f.name, count: f.items }));
  const of: SellFolder[] = (ofQ.data?.list ?? []).map((f) => ({ ref: `of:${f.id}`, name: f.name, count: f.mediaCount ?? 0 }));
  return {
    vault, of,
    loading: internalQ.isPending || ofQ.isPending,
    error: internalQ.isError || ofQ.isError,
  };
}
