"use client";

import type { QueryClient, QueryKey } from "@tanstack/react-query";

import { cacheSummaryKey, mirrorItemsQuery, type VaultCacheSummary } from "@/hooks/useVaultCacheRead";
import { fetchAllVaultLists, vaultListsKey, vaultMediaQuery } from "@/hooks/useVaultMedia";
import { vaultWholeSource } from "@/hooks/vaultRefresh";
import { vaultTileThumb } from "@/lib/mediaUrl";
import { preloadImages } from "@/lib/ofMedia";
import { relay, type VaultMedia } from "@/lib/relay";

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

export function warmVaultThumbs(list: readonly VaultMedia[], accountId: string): void {
  preloadImages(list.slice(0, 12).map((m) => vaultTileThumb(m, accountId)));
}
