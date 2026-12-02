"use client";

import { useQuery } from "@tanstack/react-query";

import { relay } from "@/lib/relay";

export interface VaultUsedMedia {
  bought: Set<number>;
  sentFree: Set<number>;
}

export function useVaultUsedMedia(accountId: string | null, enabled: boolean) {
  return useQuery<VaultUsedMedia>({
    queryKey: ["vault-used-media", accountId],
    enabled: enabled && !!accountId,
    queryFn: async () => {
      const resp = await relay.get<{ bought?: number[]; sent_free?: number[] } | null>(
        `/admin/vault/used-media?account_id=${encodeURIComponent(accountId!)}`,
      );
      return { bought: new Set(resp?.bought ?? []), sentFree: new Set(resp?.sent_free ?? []) };
    },
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });
}
