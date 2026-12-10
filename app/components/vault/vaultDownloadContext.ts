"use client";

import { createContext, useContext } from "react";

import type { DlJobArgs, DlSink, DlState } from "@/components/vault/vaultDownloadReducer";

export const VAULT_PRO_PATH = "/growth/vault-pro";

export interface VaultDownload {
  state: DlState;
  sink: DlSink | null;
  start: (a: DlJobArgs) => Promise<boolean>;
  cancel: () => void;
  clearQueue: () => void;
  resume: () => void;
  retryFailed: () => void;
  close: (discard?: boolean) => void;
  saveBatch: (index: number) => void;
  saveLinks: () => void;
  openFolder: () => void;
  keepAccounts: (ids: readonly string[]) => void;
}

export const DownloadCtx = createContext<VaultDownload | null>(null);

export function useVaultDownloadContext(): VaultDownload {
  const dl = useContext(DownloadCtx);
  if (!dl) throw new Error("useVaultDownloadContext: no VaultDownloadProvider above this component");
  return dl;
}
