"use client";

import { useCallback, useEffect } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";

import { cacheSummaryKey, mirrorItemsQuery, type VaultCacheSummary } from "@/hooks/useVaultCache";
import { fetchAllVaultLists, vaultListsKey, vaultMediaQuery } from "@/hooks/useVaultMedia";
import { vaultWholeSource } from "@/hooks/vaultRefresh";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { type Scope } from "@/contexts/ScopeContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { vaultTileThumb } from "@/lib/mediaUrl";
import { relay, type VaultMedia } from "@/lib/relay";
import { isChatterOnly } from "@/lib/session";

const VAULT_RETRY_MS = 60_000;
const BG = "background" as const;

export function preloadImages(urls: string[]): void {
  if (typeof Image === "undefined") return;
  for (const u of urls) {
    if (!u) continue;
    const img = new Image();
    img.src = u;
  }
}

export async function prefetchAccountVault(
  qc: QueryClient, accountId: string, opts: { chatterOnly: boolean },
): Promise<{ list: VaultMedia[]; fetched: boolean } | null> {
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
    return { list: data.pages[0]?.list ?? [], fetched: qc.getQueryState(key)?.dataUpdatedAt !== before };
  } catch {
    return null;
  }
}

export function openChatVaultWarmId(scope: Scope, selectedAccountId: string | null | undefined): string | null {
  return scope.kind === "all" ? selectedAccountId ?? null : null;
}

type Warm = { thumbs: boolean };
const inFlight = new WeakMap<QueryClient, Map<string, Warm>>();
const failedAt = new WeakMap<QueryClient, Map<string, number>>();

function perClient<V>(m: WeakMap<QueryClient, Map<string, V>>, qc: QueryClient): Map<string, V> {
  let v = m.get(qc);
  if (!v) m.set(qc, v = new Map());
  return v;
}

function warmAccountVault(qc: QueryClient, accountId: string, chatterOnly: boolean, thumbs: boolean): void {
  const running = perClient(inFlight, qc);
  const failed = perClient(failedAt, qc);
  const joined = running.get(accountId);
  if (joined) {
    joined.thumbs ||= thumbs;
    return;
  }
  const at = failed.get(accountId);
  if (at !== undefined && Date.now() - at < VAULT_RETRY_MS) return;
  const warm: Warm = { thumbs };
  running.set(accountId, warm);
  void prefetchAccountVault(qc, accountId, { chatterOnly }).then((r) => {
    running.delete(accountId);
    if (r === null) {
      failed.set(accountId, Date.now());
      return;
    }
    failed.delete(accountId);
    if (warm.thumbs && r.fetched) preloadImages(r.list.slice(0, 12).map((m) => vaultTileThumb(m, accountId)));
  });
}

export function useAccountVaultWarm(
  openAccountId: string | null = null,
): (accountId: string, opts?: { thumbs?: boolean }) => void {
  const qc = useQueryClient();
  const chatterOnly = isChatterOnly(useOptionalUser()?.user, useOptionalChatter()?.chatter);
  const warm = useCallback((accountId: string, opts?: { thumbs?: boolean }) => {
    if (accountId) warmAccountVault(qc, accountId, chatterOnly, !!opts?.thumbs);
  }, [qc, chatterOnly]);
  useEffect(() => { if (openAccountId) warm(openAccountId); }, [openAccountId, warm]);
  return warm;
}
