"use client";

import { Check, Loader2 } from "lucide-react";

import { type VaultDriftPhase } from "@/hooks/useVaultDriftCheck";

export function VaultSyncToast({ phase }: { phase: VaultDriftPhase }) {
  if (phase === "idle") return null;
  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="vault-sync-toast"
      className="fixed bottom-4 right-4 z-[1200] flex items-center gap-2 rounded-lg border border-border bg-panel px-3.5 py-2.5 text-xs font-medium text-fg shadow-lg"
    >
      {phase === "syncing" ? (
        <>
          <Loader2 className="h-3.5 w-3.5 animate-spin text-accent shrink-0" aria-hidden />
          <span>Updating vault cache… getting new content…</span>
        </>
      ) : (
        <>
          <Check className="h-3.5 w-3.5 text-ok shrink-0" aria-hidden />
          <span>Vault cache updated</span>
        </>
      )}
    </div>
  );
}
