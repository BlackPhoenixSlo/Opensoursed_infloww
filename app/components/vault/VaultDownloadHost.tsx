"use client";

import { useEffect, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";

import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import { DownloadCtx, VAULT_PRO_PATH, type VaultDownload } from "./vaultDownloadContext";
import { initialDownloadState } from "./vaultDownloadState";

const panelMod = lazyModule(() => import("./VaultDownloadPanel"));

const NOOP = () => {};

const IDLE_DOWNLOAD: VaultDownload = {
  state: initialDownloadState,
  sink: null,
  start: async () => false,
  cancel: NOOP,
  clearQueue: NOOP,
  resume: NOOP,
  retryFailed: NOOP,
  close: NOOP,
  saveBatch: NOOP,
  saveLinks: NOOP,
  openFolder: NOOP,
  keepAccounts: NOOP,
};

export function VaultDownloadHost({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [everLoaded, setEverLoaded] = useState(() => pathname === VAULT_PRO_PATH);
  const [dl, setDl] = useState<VaultDownload | null>(null);

  useEffect(() => {
    if (pathname === VAULT_PRO_PATH) setEverLoaded(true);
  }, [pathname]);

  const mod = useLazyModule(panelMod, everLoaded);

  return (
    <DownloadCtx.Provider value={dl ?? IDLE_DOWNLOAD}>
      {children}
      {mod ? <mod.VaultDownloadMount onReady={setDl} /> : null}
    </DownloadCtx.Provider>
  );
}
