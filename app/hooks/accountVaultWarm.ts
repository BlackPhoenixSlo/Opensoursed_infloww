import type { QueryClient, QueryKey } from "@tanstack/react-query";

import {
  cancelVaultWarm, prefetchAccountVault, warmAccountMirrorFolders, warmVaultThumbs,
} from "@/hooks/accountVaultPrefetch";
import { cacheSummaryKey, type VaultCacheSummary } from "@/hooks/useVaultCacheRead";
import { vaultWholeSource } from "@/hooks/vaultRefresh";
import type { FanId } from "@/lib/fanId";
import { whenVisible } from "@/lib/idle";

const VAULT_RETRY_MS = 60_000;
const VAULT_WARM_TTL_MS = 5 * 60_000;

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

function chatterFolderAccessAllowed(qc: QueryClient, accountId: string, chatterOnly: boolean): boolean {
  if (!chatterOnly) return true;
  const access = qc.getQueryData<{ restricted?: boolean }>(["chatter", "folder-access", accountId]);
  return access !== undefined && !access.restricted;
}

export function warmFanMirrorOnly(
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
    cancelFolder = warmAccountMirrorFolders(qc, accountId, fanId, 1);
  });
  return () => {
    cancelled = true;
    stopVis();
    cancelFolder?.();
  };
}

export function warmAccountVault(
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
      cancelVaultWarm();
    };
  }
  const prevAccountId = active.accountId;
  active.stopVis?.();
  active.stopVis = null;
  active.gen += 1;
  active.accountId = accountId;
  const myGen = active.gen;
  if (prevAccountId !== null && prevAccountId !== accountId) {
    cancelVaultWarm();
  }
  const cancel = () => {
    if (active.gen !== myGen) return;
    active.gen += 1;
    active.accountId = null;
    active.stopVis?.();
    active.stopVis = null;
    cancelVaultWarm();
  };

  const memo = `${accountId}:${chatterOnly}`;
  const prev = last.get(memo);
  if (prev && Date.now() - prev.at < (prev.ok ? VAULT_WARM_TTL_MS : VAULT_RETRY_MS)
    && (!prev.key || qc.getQueryData(prev.key) !== undefined)) {
    if (prev.ok && prev.mirror && fanId != null && chatterFolderAccessAllowed(qc, accountId, chatterOnly)) {
      active.stopVis = whenVisible(() => {
        if (active.gen !== myGen) return;
        if (!chatterFolderAccessAllowed(qc, accountId, chatterOnly)) return;
        warmAccountMirrorFolders(qc, accountId, fanId, 1);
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
    void Promise.resolve().then(async () => {
      if (isCancelled()) {
        running.delete(accountId);
        return;
      }
      const r = await prefetchAccountVault(qc, accountId, { chatterOnly, isCancelled });
      running.delete(accountId);
      if (isCancelled()) return;
      last.set(memo, { at: Date.now(), ok: r !== null, key: r?.key, mirror: r?.mirror });
      if (r && warm.thumbs && r.fetched) warmVaultThumbs(r.list, accountId, { mirror: r.mirror });
      if (r?.mirror && chatterFolderAccessAllowed(qc, accountId, chatterOnly)) {
        warmAccountMirrorFolders(qc, accountId, warm.fanId);
      }
    }).catch(() => {
      running.delete(accountId);
      if (!isCancelled()) last.set(memo, { at: Date.now(), ok: false });
    });
  };
  active.stopVis = whenVisible(start);
  return cancel;
}
