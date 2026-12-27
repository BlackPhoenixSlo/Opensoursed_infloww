"use client";

import { useCallback, useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import type { FanId } from "@/lib/fanId";
import { lazyModule } from "@/lib/lazyModule";
import { isChatterOnly } from "@/lib/session";

const warmMod = lazyModule(() => import("./accountVaultWarm"));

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
    const fanId = opts?.fanId ?? null;
    const run = (m: typeof import("./accountVaultWarm")) => (opts?.mirrorFoldersOnly
      ? m.warmFanMirrorOnly(qc, accountId, chatterOnly.current, fanId)
      : m.warmAccountVault(qc, accountId, chatterOnly.current, !!opts?.thumbs, fanId));
    if (warmMod.current) return run(warmMod.current);
    let cancelled = false;
    let cancel: (() => void) | undefined;
    warmMod.preload().then((m) => { if (!cancelled) cancel = run(m); }).catch(() => {});
    return () => {
      cancelled = true;
      cancel?.();
    };
  }, [qc]);
}
