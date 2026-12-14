"use client";

import type { QueryClient, QueryKey } from "@tanstack/react-query";

import { loadAccountCounts, loadFanMru, loadFanState } from "@/components/chat/vaultPickerPersist";
import { cacheSummaryKey, mirrorItemsQuery, type VaultCacheSummary } from "@/hooks/useVaultCacheRead";
import { fetchAllVaultLists, vaultListsKey, vaultMediaQuery } from "@/hooks/useVaultMedia";
import { vaultWholeSource } from "@/hooks/vaultRefresh";
import type { FanId } from "@/lib/fanId";
import { onIdle } from "@/lib/idle";
import { vaultTileThumb } from "@/lib/mediaUrl";
import { preloadImages } from "@/lib/ofMedia";
import { relay, type VaultMedia } from "@/lib/relay";

const BG = "background" as const;
const NON_MIRROR_THUMB_CAP = 12;
const THUMB_BATCH_SIZE = 8;
const THUMB_DEDUPE_CAP = 120;

const warmedThumbUrls = new Set<string>();
let cancelThumbTrickle: (() => void) | null = null;
let activeFolderJob: { accountId: string; remaining: Set<string>; cancel: () => void } | null = null;

function hasCachedPages(data: unknown): boolean {
  const pages = (data as { pages?: unknown[] } | undefined)?.pages;
  return Array.isArray(pages) && pages.length > 0;
}

function recordWarmedThumb(url: string): void {
  if (warmedThumbUrls.has(url)) return;
  if (warmedThumbUrls.size >= THUMB_DEDUPE_CAP) {
    const oldest = warmedThumbUrls.values().next().value;
    if (oldest !== undefined) warmedThumbUrls.delete(oldest);
  }
  warmedThumbUrls.add(url);
}

function waitForVisible(onVisible: () => void): () => void {
  if (typeof document === "undefined") return () => {};
  const onChange = () => {
    if (document.hidden) return;
    document.removeEventListener("visibilitychange", onChange);
    onVisible();
  };
  document.addEventListener("visibilitychange", onChange);
  return () => document.removeEventListener("visibilitychange", onChange);
}

export interface WarmDeviceEnv {
  deviceMemory?: number;
  effectiveType?: string;
  saveData?: boolean;
}

export function vaultWarmBudget(env?: WarmDeviceEnv): { thumbs: number; folders: number } {
  const nav = typeof navigator !== "undefined"
    ? navigator as Navigator & { deviceMemory?: number; connection?: { effectiveType?: string; saveData?: boolean } }
    : undefined;
  const saveData = env?.saveData ?? nav?.connection?.saveData ?? false;
  const effectiveType = env?.effectiveType ?? nav?.connection?.effectiveType;
  const mem = env?.deviceMemory ?? nav?.deviceMemory;
  if (saveData || effectiveType === "slow-2g" || effectiveType === "2g" || effectiveType === "3g") {
    return { thumbs: 12, folders: 2 };
  }
  if (mem == null || mem <= 4) return { thumbs: 20, folders: 3 };
  if (mem < 8) return { thumbs: 28, folders: 5 };
  return { thumbs: 40, folders: 7 };
}

export function cancelVaultWarm(): void {
  cancelThumbTrickle?.();
  cancelThumbTrickle = null;
  activeFolderJob?.cancel();
  activeFolderJob = null;
}

export function resetVaultWarmForTests(): void {
  cancelVaultWarm();
  warmedThumbUrls.clear();
}

export function pickWarmFolders(accountId: string, fanId: FanId | null, maxFolders: number): FanId[] {
  if (maxFolders <= 0) return [];
  const out: FanId[] = [];
  const seen = new Set<string>();
  const add = (id: FanId | null | undefined) => {
    if (id == null) return;
    const key = String(id);
    if (seen.has(key) || out.length >= maxFolders) return;
    seen.add(key);
    out.push(id);
  };
  if (fanId != null) {
    add(loadFanState(accountId, fanId)?.listId);
    for (const id of loadFanMru(accountId, fanId)) add(id);
  }
  const counts = loadAccountCounts(accountId);
  const ranked = Object.entries(counts)
    .filter(([, n]) => typeof n === "number" && n > 0)
    .sort((a, b) => b[1] - a[1]);
  for (const [rawId] of ranked) {
    const num = Number(rawId);
    add(Number.isSafeInteger(num) && String(num) === rawId ? num : rawId);
  }
  return out;
}

export async function prefetchAccountVault(
  qc: QueryClient, accountId: string, opts: { chatterOnly: boolean; isCancelled?: () => boolean },
): Promise<{ list: VaultMedia[]; fetched: boolean; key?: QueryKey; mirror?: boolean } | null> {
  try {
    if (opts.isCancelled?.()) return null;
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
      if (opts.isCancelled?.()) return null;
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
    if (opts.isCancelled?.()) return null;
    const mirror = vaultWholeSource(summary) === "mirror";
    const mq = mirrorItemsQuery({ accountId }, { priority: BG });
    const lq = vaultMediaQuery({ accountId }, { priority: BG });
    const key = mirror ? mq.queryKey : lq.queryKey;
    const before = qc.getQueryState(key)?.dataUpdatedAt;
    const data = mirror ? await qc.fetchInfiniteQuery(mq) : await qc.fetchInfiniteQuery(lq);
    await lists;
    return {
      list: data.pages[0]?.list ?? [],
      fetched: qc.getQueryState(key)?.dataUpdatedAt !== before,
      key,
      ...(mirror ? { mirror: true } : {}),
    };
  } catch {
    return null;
  }
}

export function warmVaultThumbs(
  list: readonly VaultMedia[],
  accountId: string,
  opts?: { mirror?: boolean; budget?: number },
): () => void {
  cancelThumbTrickle?.();
  cancelThumbTrickle = null;
  const maxForModel = opts?.mirror
    ? (opts.budget ?? vaultWarmBudget().thumbs)
    : NON_MIRROR_THUMB_CAP;
  const pending: string[] = [];
  const cap = Math.min(list.length, maxForModel);
  for (let i = 0; i < cap; i++) {
    const m = list[i];
    const url = opts?.mirror
      ? (m._thumb?.startsWith("/admin/vault-ai/thumb") ? vaultTileThumb(m, accountId) : "")
      : vaultTileThumb(m, accountId);
    if (!url || warmedThumbUrls.has(url)) continue;
    pending.push(url);
  }
  if (pending.length === 0) return () => {};

  let idx = 0;
  let stopped = false;
  let stopIdle: (() => void) | null = null;
  let stopVis: (() => void) | null = null;
  const pump = () => {
    stopIdle = null;
    if (stopped) return;
    if (typeof document !== "undefined" && document.hidden) {
      stopVis = waitForVisible(() => {
        stopVis = null;
        if (!stopped && idx < pending.length) stopIdle = onIdle(pump, 1_500);
      });
      return;
    }
    const chunk: string[] = [];
    while (idx < pending.length && chunk.length < THUMB_BATCH_SIZE) {
      const u = pending[idx++];
      if (warmedThumbUrls.has(u)) continue;
      recordWarmedThumb(u);
      chunk.push(u);
    }
    if (chunk.length > 0) preloadImages(chunk);
    if (idx < pending.length) {
      stopIdle = onIdle(pump, 1_500);
    } else if (cancelThumbTrickle === cancel) {
      cancelThumbTrickle = null;
    }
  };

  const cancel = () => {
    stopped = true;
    stopIdle?.();
    stopIdle = null;
    stopVis?.();
    stopVis = null;
    if (cancelThumbTrickle === cancel) cancelThumbTrickle = null;
  };
  cancelThumbTrickle = cancel;
  pump();
  return cancel;
}

export function warmAccountMirrorFolders(
  qc: QueryClient,
  accountId: string,
  fanId: FanId | null,
  maxFolders?: number,
): () => void {
  const folders = pickWarmFolders(accountId, fanId, maxFolders ?? vaultWarmBudget().folders);
  if (folders.length === 0) return () => {};
  const saved = fanId != null ? loadFanState(accountId, fanId) : null;
  const filterOpts = saved != null
    ? { type: saved.type, sort: saved.sort === "oldest" ? "oldest" as const : "newest" as const }
    : {};
  const entries = folders
    .map((folderId) => {
      const mq = mirrorItemsQuery({ accountId, ofFolderId: folderId, ...filterOpts }, { priority: BG });
      return { mq, key: JSON.stringify(mq.queryKey) };
    })
    .filter(({ mq }) => !hasCachedPages(qc.getQueryState(mq.queryKey)?.data));
  if (entries.length === 0) return () => {};

  if (
    activeFolderJob
    && activeFolderJob.accountId === accountId
    && entries.every(({ key }) => activeFolderJob!.remaining.has(key))
  ) {
    return () => {};
  }

  activeFolderJob?.cancel();
  activeFolderJob = null;

  const remaining = new Set(entries.map((e) => e.key));
  let idx = 0;
  let stopped = false;
  let stopIdle: (() => void) | null = null;
  let stopVis: (() => void) | null = null;
  const cancel = () => {
    stopped = true;
    stopIdle?.();
    stopIdle = null;
    stopVis?.();
    stopVis = null;
    remaining.clear();
    if (activeFolderJob?.cancel === cancel) activeFolderJob = null;
  };
  const step = () => {
    stopIdle = null;
    if (stopped || idx >= entries.length) {
      if (activeFolderJob?.cancel === cancel) activeFolderJob = null;
      return;
    }
    if (typeof document !== "undefined" && document.hidden) {
      stopVis = waitForVisible(() => {
        stopVis = null;
        if (!stopped && idx < entries.length) stopIdle = onIdle(step, 2_000);
      });
      return;
    }
    const { mq, key } = entries[idx++];
    remaining.delete(key);
    const next = () => {
      if (!stopped && idx < entries.length) {
        stopIdle = onIdle(step, 2_000);
      } else if (activeFolderJob?.cancel === cancel) {
        activeFolderJob = null;
      }
    };
    if (hasCachedPages(qc.getQueryState(mq.queryKey)?.data)) {
      next();
      return;
    }
    void qc.prefetchInfiniteQuery(mq).catch(() => {}).finally(next);
  };
  activeFolderJob = { accountId, remaining, cancel };
  stopIdle = onIdle(step, 2_000);
  return cancel;
}
