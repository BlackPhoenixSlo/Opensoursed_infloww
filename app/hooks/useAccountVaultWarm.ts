"use client";

import { useCallback, useEffect, useRef } from "react";
import { useQueryClient, type QueryClient, type QueryKey } from "@tanstack/react-query";

import { cacheSummaryKey, mirrorItemsQuery, type VaultCacheSummary } from "@/hooks/useVaultCache";
import { fetchAllVaultLists, vaultListsKey, vaultMediaQuery } from "@/hooks/useVaultMedia";
import { vaultWholeSource } from "@/hooks/vaultRefresh";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { vaultTileThumb } from "@/lib/mediaUrl";
import { preloadImages } from "@/lib/ofMedia";
import { relay, type VaultMedia } from "@/lib/relay";
import { isChatterOnly } from "@/lib/session";

const VAULT_RETRY_MS = 60_000;
const VAULT_WARM_TTL_MS = 5 * 60_000;
const BG = "background" as const;

export async function prefetchAccountVault(
  qc: QueryClient, accountId: string, opts: { chatterOnly: boolean },
): Promise<{ list: VaultMedia[]; fetched: boolean; key?: QueryKey } | null> {
  try {
    const lists = qc.prefetchQuery({
      queryKey: vaultListsKey(accountId),
      queryFn: () => fetchAllVaultLists({ accountId, priority: BG }),
      staleTime: 5 * 60 * 1000,
    });
    if (opts.chatterOnly) {
      const access = await qc.fetchQuery({
        queryKey: ["chatter", "folder-access", accountId],
        queryFn: () => relay.get<{ restricted?: boolean }>(
          `/chatter/me/folder-access?account_id=${encodeURIComponent(accountId)}`, { priority: BG },
        ),
        staleTime: 30_000,
      });
      if (access.restricted) {
        await lists;
        return { list: [], fetched: false };
      }
    }
    const summary = await qc.fetchQuery({
      queryKey: cacheSummaryKey(accountId),
      queryFn: () => relay.get<VaultCacheSummary>(
        `/admin/vault-ai/cache/summary?account_id=${encodeURIComponent(accountId)}`, { priority: BG },
      ),
      staleTime: 10_000,
    }).catch(() => null);
    const mirror = vaultWholeSource(summary) === "mirror";
    const mq = mirrorItemsQuery({ accountId }, { priority: BG });
    const lq = vaultMediaQuery({ accountId }, { priority: BG });
    const key = mirror ? mq.queryKey : lq.queryKey;
    const before = qc.getQueryState(key)?.dataUpdatedAt;
    const data = mirror ? await qc.fetchInfiniteQuery(mq) : await qc.fetchInfiniteQuery(lq);
    await lists;
    return { list: data.pages[0]?.list ?? [], fetched: qc.getQueryState(key)?.dataUpdatedAt !== before, key };
  } catch {
    return null;
  }
}

type Warm = { thumbs: boolean };
const inFlight = new WeakMap<QueryClient, Map<string, Warm>>();
const lastWarm = new WeakMap<QueryClient, Map<string, { at: number; ok: boolean; key?: QueryKey }>>();

function perClient<V>(m: WeakMap<QueryClient, Map<string, V>>, qc: QueryClient): Map<string, V> {
  let v = m.get(qc);
  if (!v) m.set(qc, v = new Map());
  return v;
}

function warmAccountVault(qc: QueryClient, accountId: string, chatterOnly: boolean, thumbs: boolean): void {
  const running = perClient(inFlight, qc);
  const last = perClient(lastWarm, qc);
  const joined = running.get(accountId);
  if (joined) {
    joined.thumbs ||= thumbs;
    return;
  }
  const memo = `${accountId}:${chatterOnly}`;
  const prev = last.get(memo);
  if (prev && Date.now() - prev.at < (prev.ok ? VAULT_WARM_TTL_MS : VAULT_RETRY_MS)
    && (!prev.key || qc.getQueryData(prev.key) !== undefined)) return;
  const warm: Warm = { thumbs };
  running.set(accountId, warm);
  void prefetchAccountVault(qc, accountId, { chatterOnly }).then((r) => {
    running.delete(accountId);
    last.set(memo, { at: Date.now(), ok: r !== null, key: r?.key });
    if (r && warm.thumbs && r.fetched) preloadImages(r.list.slice(0, 12).map((m) => vaultTileThumb(m, accountId)));
  });
}

export function useAccountVaultWarm(): (accountId: string, opts?: { thumbs?: boolean }) => void {
  const qc = useQueryClient();
  const chatterOnlyNow = isChatterOnly(useOptionalUser()?.user, useOptionalChatter()?.chatter);
  const chatterOnly = useRef(chatterOnlyNow);
  useEffect(() => { chatterOnly.current = chatterOnlyNow; }, [chatterOnlyNow]);
  return useCallback((accountId: string, opts?: { thumbs?: boolean }) => {
    if (accountId) warmAccountVault(qc, accountId, chatterOnly.current, !!opts?.thumbs);
  }, [qc]);
}
