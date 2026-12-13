"use client";

import { useCallback, useEffect, useRef } from "react";
import { useQueryClient, type QueryClient, type QueryKey } from "@tanstack/react-query";

import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { cacheSummaryKey, type VaultCacheSummary } from "@/hooks/useVaultCacheRead";
import { vaultWholeSource } from "@/hooks/vaultRefresh";
import type { FanId } from "@/lib/fanId";
import { lazyModule } from "@/lib/lazyModule";
import { isChatterOnly } from "@/lib/session";

const VAULT_RETRY_MS = 60_000;
const VAULT_WARM_TTL_MS = 5 * 60_000;
const prefetchMod = lazyModule(() => import("./accountVaultPrefetch"));
let loadedPrefetchMod: typeof import("./accountVaultPrefetch") | null = null;

type Warm = { thumbs: boolean; fanId: FanId | null };
type ActiveScope = { gen: number; accountId: string | null; stopVis: (() => void) | null };
const inFlight = new WeakMap<QueryClient, Map<string, Warm>>();
const lastWarm = new WeakMap<QueryClient, Map<string, { at: number; ok: boolean; key?: QueryKey; mirror?: boolean }>>();
const activeScopes = new WeakMap<QueryClient, ActiveScope>();

function perClient<V>(m: WeakMap<QueryClient, Map<string, V>>, qc: QueryClient): Map<string, V> {
  let v = m.get(qc);
  if (!v) m.set(qc, v = new Map());
  return v;
}

function scopeFor(qc: QueryClient): ActiveScope {
  let s = activeScopes.get(qc);
  if (!s) activeScopes.set(qc, s = { gen: 0, accountId: null, stopVis: null });
  return s;
}

function whenVisible(fn: () => void): () => void {
  if (typeof document === "undefined" || !document.hidden) {
    fn();
    return () => {};
  }
  const onChange = () => {
    if (document.hidden) return;
    document.removeEventListener("visibilitychange", onChange);
    fn();
  };
  document.addEventListener("visibilitychange", onChange);
  return () => document.removeEventListener("visibilitychange", onChange);
}

function loadPrefetch() {
  return prefetchMod.preload().then((mod) => {
    loadedPrefetchMod = mod;
    return mod;
  });
}

function chatterFolderAccessAllowed(qc: QueryClient, accountId: string, chatterOnly: boolean): boolean {
  if (!chatterOnly) return true;
  const access = qc.getQueryData<{ restricted?: boolean }>(["chatter", "folder-access", accountId]);
  return access !== undefined && !access.restricted;
}

function warmFanMirrorOnly(
  qc: QueryClient,
  accountId: string,
  chatterOnly: boolean,
  fanId: FanId | null,
): () => void {
  if (fanId == null) return () => {};
  const running = perClient(inFlight, qc);
  const inFlightWarm = running.get(accountId);
  if (inFlightWarm) inFlightWarm.fanId = fanId;
  if (!chatterFolderAccessAllowed(qc, accountId, chatterOnly)) return () => {};
  const last = perClient(lastWarm, qc);
  const prev = last.get(`${accountId}:${chatterOnly}`);
  const summary = qc.getQueryData<VaultCacheSummary>(cacheSummaryKey(accountId));
  const isMirror = (prev?.ok && prev.mirror) || vaultWholeSource(summary) === "mirror";
  if (!isMirror) return () => {};
  const active = scopeFor(qc);
  let cancelled = false;
  let cancelFolder: (() => void) | null = null;
  const stopVis = whenVisible(() => {
    if (cancelled) return;
    if (active.accountId !== null && active.accountId !== accountId) return;
    if (!chatterFolderAccessAllowed(qc, accountId, chatterOnly)) return;
    void loadPrefetch().then((mod) => {
      if (cancelled) return;
      if (active.accountId !== null && active.accountId !== accountId) return;
      if (!chatterFolderAccessAllowed(qc, accountId, chatterOnly)) return;
      cancelFolder = mod.warmAccountMirrorFolders(qc, accountId, fanId, 1);
    }).catch(() => {});
  });
  return () => {
    cancelled = true;
    stopVis();
    cancelFolder?.();
  };
}

function warmAccountVault(
  qc: QueryClient,
  accountId: string,
  chatterOnly: boolean,
  thumbs: boolean,
  fanId: FanId | null,
): () => void {
  const running = perClient(inFlight, qc);
  const last = perClient(lastWarm, qc);
  const active = scopeFor(qc);
  const joined = running.get(accountId);
  if (joined && active.accountId === accountId) {
    joined.thumbs ||= thumbs;
    if (fanId != null) joined.fanId = fanId;
    const myGen = active.gen;
    return () => {
      if (active.gen !== myGen) return;
      active.gen += 1;
      active.accountId = null;
      active.stopVis?.();
      active.stopVis = null;
      loadedPrefetchMod?.cancelVaultWarm();
    };
  }
  const prevAccountId = active.accountId;
  active.stopVis?.();
  active.stopVis = null;
  active.gen += 1;
  active.accountId = accountId;
  const myGen = active.gen;
  if (prevAccountId !== null && prevAccountId !== accountId) {
    loadedPrefetchMod?.cancelVaultWarm();
  }
  const cancel = () => {
    if (active.gen !== myGen) return;
    active.gen += 1;
    active.accountId = null;
    active.stopVis?.();
    active.stopVis = null;
    loadedPrefetchMod?.cancelVaultWarm();
  };

  const memo = `${accountId}:${chatterOnly}`;
  const prev = last.get(memo);
  if (prev && Date.now() - prev.at < (prev.ok ? VAULT_WARM_TTL_MS : VAULT_RETRY_MS)
    && (!prev.key || qc.getQueryData(prev.key) !== undefined)) {
    if (prev.ok && prev.mirror && fanId != null && chatterFolderAccessAllowed(qc, accountId, chatterOnly)) {
      active.stopVis = whenVisible(() => {
        if (active.gen !== myGen) return;
        if (!chatterFolderAccessAllowed(qc, accountId, chatterOnly)) return;
        void loadPrefetch().then((mod) => {
          if (active.gen !== myGen) return;
          if (!chatterFolderAccessAllowed(qc, accountId, chatterOnly)) return;
          mod.warmAccountMirrorFolders(qc, accountId, fanId, 1);
        }).catch(() => {});
      });
    }
    return cancel;
  }

  const start = () => {
    if (active.gen !== myGen) return;
    const existing = running.get(accountId);
    if (existing) {
      existing.thumbs ||= thumbs;
      if (fanId != null) existing.fanId = fanId;
      return;
    }
    const warm: Warm = { thumbs, fanId };
    running.set(accountId, warm);
    const isCancelled = () => active.gen !== myGen || active.accountId !== accountId;
    void loadPrefetch().then(async (mod) => {
      if (isCancelled()) {
        running.delete(accountId);
        return;
      }
      const r = await mod.prefetchAccountVault(qc, accountId, { chatterOnly, isCancelled });
      running.delete(accountId);
      if (isCancelled()) return;
      last.set(memo, { at: Date.now(), ok: r !== null, key: r?.key, mirror: r?.mirror });
      if (r && warm.thumbs && r.fetched) mod.warmVaultThumbs(r.list, accountId, { mirror: r.mirror });
      if (r?.mirror && chatterFolderAccessAllowed(qc, accountId, chatterOnly)) {
        mod.warmAccountMirrorFolders(qc, accountId, warm.fanId);
      }
    }).catch(() => {
      running.delete(accountId);
      if (!isCancelled()) last.set(memo, { at: Date.now(), ok: false });
    });
  };
  active.stopVis = whenVisible(start);
  return cancel;
}

export interface VaultWarmOpts {
  thumbs?: boolean;
  fanId?: FanId | null;
  mirrorFoldersOnly?: boolean;
}

export function useAccountVaultWarm(): (accountId: string, opts?: VaultWarmOpts) => (() => void) | void {
  const qc = useQueryClient();
  const chatterOnlyNow = isChatterOnly(useOptionalUser()?.user, useOptionalChatter()?.chatter);
  const chatterOnly = useRef(chatterOnlyNow);
  useEffect(() => { chatterOnly.current = chatterOnlyNow; }, [chatterOnlyNow]);
  return useCallback((accountId: string, opts?: VaultWarmOpts) => {
    if (!accountId) return;
    if (opts?.mirrorFoldersOnly) {
      return warmFanMirrorOnly(qc, accountId, chatterOnly.current, opts.fanId ?? null);
    }
    return warmAccountVault(qc, accountId, chatterOnly.current, !!opts?.thumbs, opts?.fanId ?? null);
  }, [qc]);
}
