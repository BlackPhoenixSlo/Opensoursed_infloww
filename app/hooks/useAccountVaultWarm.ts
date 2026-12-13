"use client";

import { useCallback, useEffect, useRef } from "react";
import { useQueryClient, type QueryClient, type QueryKey } from "@tanstack/react-query";

import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import type { FanId } from "@/lib/fanId";
import { lazyModule } from "@/lib/lazyModule";
import { isChatterOnly } from "@/lib/session";

const VAULT_RETRY_MS = 60_000;
const VAULT_WARM_TTL_MS = 5 * 60_000;
const prefetchMod = lazyModule(() => import("./accountVaultPrefetch"));

type Warm = { thumbs: boolean; fanId: FanId | null };
const inFlight = new WeakMap<QueryClient, Map<string, Warm>>();
const lastWarm = new WeakMap<QueryClient, Map<string, { at: number; ok: boolean; key?: QueryKey; mirror?: boolean }>>();

function perClient<V>(m: WeakMap<QueryClient, Map<string, V>>, qc: QueryClient): Map<string, V> {
  let v = m.get(qc);
  if (!v) m.set(qc, v = new Map());
  return v;
}

function warmAccountVault(
  qc: QueryClient,
  accountId: string,
  chatterOnly: boolean,
  thumbs: boolean,
  fanId: FanId | null,
): void {
  const running = perClient(inFlight, qc);
  const last = perClient(lastWarm, qc);
  const joined = running.get(accountId);
  if (joined) {
    joined.thumbs ||= thumbs;
    if (fanId != null) joined.fanId = fanId;
    return;
  }
  const memo = `${accountId}:${chatterOnly}`;
  const prev = last.get(memo);
  if (prev && Date.now() - prev.at < (prev.ok ? VAULT_WARM_TTL_MS : VAULT_RETRY_MS)
    && (!prev.key || qc.getQueryData(prev.key) !== undefined)) {
    if (prev.ok && prev.mirror && fanId != null) {
      void prefetchMod.preload().then((mod) => {
        mod.warmAccountMirrorFolders(qc, accountId, fanId, 1);
      }).catch(() => {});
    }
    return;
  }
  const warm: Warm = { thumbs, fanId };
  running.set(accountId, warm);
  void prefetchMod.preload().then(async (mod) => {
    const r = await mod.prefetchAccountVault(qc, accountId, { chatterOnly });
    running.delete(accountId);
    last.set(memo, { at: Date.now(), ok: r !== null, key: r?.key, mirror: r?.mirror });
    if (r && warm.thumbs && r.fetched) mod.warmVaultThumbs(r.list, accountId, { mirror: r.mirror });
    if (r?.mirror) mod.warmAccountMirrorFolders(qc, accountId, warm.fanId);
  }).catch(() => {
    running.delete(accountId);
    last.set(memo, { at: Date.now(), ok: false });
  });
}

export function useAccountVaultWarm(): (accountId: string, opts?: { thumbs?: boolean; fanId?: FanId | null }) => void {
  const qc = useQueryClient();
  const chatterOnlyNow = isChatterOnly(useOptionalUser()?.user, useOptionalChatter()?.chatter);
  const chatterOnly = useRef(chatterOnlyNow);
  useEffect(() => { chatterOnly.current = chatterOnlyNow; }, [chatterOnlyNow]);
  return useCallback((accountId: string, opts?: { thumbs?: boolean; fanId?: FanId | null }) => {
    if (accountId) warmAccountVault(qc, accountId, chatterOnly.current, !!opts?.thumbs, opts?.fanId ?? null);
  }, [qc]);
}
