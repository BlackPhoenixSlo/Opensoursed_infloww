"use client";

import { createContext, useContext } from "react";

import type { DlJobArgs, DlSink, DlState } from "@/components/vault/vaultDownloadReducer";

export const VAULT_PRO_PATH = "/growth/vault-pro";

export const initialDownloadState: DlState = {
  phase: "idle", mode: null, label: "", accountId: "", creator: "", folder: null, savedAt: null, items: [],
  directAllowed: false, directStrikes: 0, sink: "folder", batches: [], links: "none", runError: "", note: "",
  picking: false, pickFor: "", claim: 0, attempt: 0, jobId: 0, retryOf: null, seq: 0, jobs: [], paused: false, finished: [],
};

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
