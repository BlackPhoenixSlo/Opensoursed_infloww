"use client";


import { useQuery, type QueryClient } from "@tanstack/react-query";

import { relay } from "@/lib/relay";
import { type FanId } from "@/lib/fanId";

export interface FanVaultEntry {
  send_count: number;
  last_sent_at: string | null;
  last_price_cents: number;
  was_purchased: boolean;
  last_purchase_at: string | null;
  total_paid_cents: number;
  currency?: string | null;
}

export interface FanVaultHistoryResp {
  by_media: Record<string, FanVaultEntry>;
  currency?: string | null;
}

// by_media always set: a reply without it used to crash the whole Thread.
export function normalizeVaultHistory(resp: Partial<FanVaultHistoryResp> | null | undefined): FanVaultHistoryResp {
  const byMedia = resp?.by_media ?? {};
  if (resp?.currency === undefined) return { ...resp, by_media: byMedia };
  const currency = resp.currency;
  return { ...resp, by_media: Object.fromEntries(Object.entries(byMedia).map(([k, e]) => [k, { ...e, currency }])) };
}

export function vaultHistoryKey(accountId: string | null, fanId: FanId | null) {
  return ["vault-history", accountId, fanId] as const;
}

export async function setVaultHistory(
  qc: QueryClient,
  accountId: string | null,
  fanId: FanId | null,
  history: Partial<FanVaultHistoryResp> | null | undefined,
): Promise<boolean> {
  if (!history || typeof history.by_media !== "object" || history.by_media === null) return false;
  const queryKey = vaultHistoryKey(accountId, fanId);
  await qc.cancelQueries({ queryKey, exact: true });
  qc.setQueryData<FanVaultHistoryResp>(queryKey, normalizeVaultHistory(history));
  return true;
}

export function useFanVaultHistory(
  accountId: string | null,
  fanId: FanId | null,
  enabled = true,
) {
  return useQuery<FanVaultHistoryResp>({
    queryKey: vaultHistoryKey(accountId, fanId),
    enabled: enabled && !!accountId && fanId != null,
    queryFn: async () => {
      const qs = new URLSearchParams({
        account_id: accountId!,
        fan_id: String(fanId),
      });
      return normalizeVaultHistory(await relay.get<Partial<FanVaultHistoryResp> | null>(`/admin/vault/fan-history?${qs.toString()}`));
    },
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });
}
