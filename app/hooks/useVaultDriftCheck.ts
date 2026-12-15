"use client";

import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { invalidateVaultGrid } from "@/hooks/useVaultCacheRead";
import { type FanId } from "@/lib/fanId";
import { relay } from "@/lib/relay";

export type VaultDriftPhase = "idle" | "syncing" | "done";

interface DriftCheckResp {
  checked?: boolean;
  drifted?: boolean;
  sync_all?: boolean;
  drifted_folders?: number[];
}

interface DriftRepairResp {
  repaired?: boolean;
  new?: number;
  incomplete_folders?: number[];
}

export const DRIFT_DONE_MS = 2500;

export function driftCheckPath(accountId: string, activeFolderId: FanId | null, repair = false): string {
  const q = new URLSearchParams({ account_id: accountId });
  if (activeFolderId != null) q.set("of_folder_id", String(activeFolderId));
  if (repair) q.set("repair", "1");
  return `/admin/vault-ai/check-drift?${q.toString()}`;
}

export function useVaultDriftCheck({
  accountId,
  enabled,
  activeFolderId,
}: {
  accountId: string | null;
  enabled: boolean;
  activeFolderId: FanId | null;
}): VaultDriftPhase {
  const qc = useQueryClient();
  const [phase, setPhase] = useState<VaultDriftPhase>("idle");
  const ranForRef = useRef<string | null>(null);
  const folderRef = useRef<FanId | null>(activeFolderId);
  folderRef.current = activeFolderId;

  useEffect(() => {
    if (!enabled || !accountId) {
      ranForRef.current = null;
      setPhase("idle");
      return;
    }
    if (ranForRef.current === accountId) return;
    ranForRef.current = accountId;

    let cancelled = false;
    let doneTimer: ReturnType<typeof setTimeout> | null = null;
    const ac = new AbortController();

    (async () => {
      try {
        const check = await relay.post<DriftCheckResp>(
          driftCheckPath(accountId, folderRef.current, false),
          undefined,
          { accountId },
          ac.signal,
        );
        if (cancelled || !check?.drifted) return;
        setPhase("syncing");
        const rep = await relay.post<DriftRepairResp>(
          driftCheckPath(accountId, folderRef.current, true),
          undefined,
          { accountId },
          ac.signal,
        );
        if (cancelled) return;
        const partial = (rep?.incomplete_folders?.length ?? 0) > 0;
        if (rep?.repaired || (rep?.new ?? 0) > 0) {
          await invalidateVaultGrid(qc, accountId);
        }
        if (cancelled) return;
        if (rep?.repaired && !partial) {
          setPhase("done");
          doneTimer = setTimeout(() => {
            if (!cancelled) setPhase("idle");
          }, DRIFT_DONE_MS);
        } else {
          setPhase("idle");
        }
      } catch {
        if (!cancelled) setPhase("idle");
      }
    })();

    return () => {
      cancelled = true;
      ac.abort();
      if (doneTimer != null) clearTimeout(doneTimer);
    };
  }, [accountId, enabled, qc]);

  return phase;
}
