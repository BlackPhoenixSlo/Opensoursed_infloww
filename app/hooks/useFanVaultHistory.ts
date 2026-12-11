"use client";


import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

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

export function fanHistorySyncKey(accountId: string | null, fanId: FanId | null) {
  return ["fan-history-sync", accountId, fanId] as const;
}

const FAN_HISTORY_SYNC_STALE_MS = 10 * 60_000;

export function fanHistorySyncQuery(qc: QueryClient, accountId: string, fanId: FanId) {
  return {
    queryKey: fanHistorySyncKey(accountId, fanId),
    staleTime: FAN_HISTORY_SYNC_STALE_MS,
    gcTime: FAN_HISTORY_SYNC_STALE_MS,
    retry: false as const,
    refetchOnWindowFocus: false as const,
    queryFn: async ({ signal }: { signal: AbortSignal }) => {
      const resp = await relay.post<{ history?: Partial<FanVaultHistoryResp> | null } | undefined>(
        "/admin/vault/fan-history/sync",
        { account_id: accountId, fan_id: fanId },
        { accountId, priority: "background" },
        signal,
      );
      if (!signal.aborted) await setVaultHistory(qc, accountId, fanId, resp?.history);
      return true;
    },
  };
}

export async function syncFanVaultHistory(
  qc: QueryClient,
  accountId: string | null,
  fanId: FanId | null,
): Promise<{ ok: boolean; history: FanVaultHistoryResp | undefined }> {
  if (!accountId || fanId == null) return { ok: true, history: undefined };
  let ok = true;
  try {
    await qc.fetchQuery(fanHistorySyncQuery(qc, accountId, fanId));
  } catch {
    ok = false;
  }
  return { ok, history: qc.getQueryData<FanVaultHistoryResp>(vaultHistoryKey(accountId, fanId)) };
}

export function useFanHistorySync(
  accountId: string | null,
  fanId: FanId | null,
  enabled = true,
) {
  const qc = useQueryClient();
  return useQuery({
    ...fanHistorySyncQuery(qc, accountId ?? "", fanId ?? ""),
    enabled: enabled && !!accountId && fanId != null,
  });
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
