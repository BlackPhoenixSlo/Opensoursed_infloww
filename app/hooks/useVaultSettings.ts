"use client";


import { useQuery, type QueryClient } from "@tanstack/react-query";

import { relay } from "@/lib/relay";
import { internalFoldersKey } from "@/hooks/useInternalFolders";
import { syncStandardFolders } from "@/hooks/useStandardFolders";

export interface VaultSettings {
  folder_price_final: boolean; standard_folders: boolean; hide_standard_folders: boolean; solo_sequences: boolean;
}
export const vaultSettingsKey = (accountId: string) => ["vault-settings", accountId] as const;

// Owner scope: a folder-limited chatter's read 403s, so `data` stays undefined.
export function useVaultSettings(accountId: string, enabled = true) {
  return useQuery<VaultSettings>({
    queryKey: vaultSettingsKey(accountId),
    queryFn: () => relay.get<VaultSettings>(
      `/admin/vault-ai/settings?account_id=${encodeURIComponent(accountId)}`, { accountId }),
    enabled,
    staleTime: 60_000,
    retry: false,
  });
}

export async function setVaultSetting(qc: QueryClient, accountId: string, patch: Partial<VaultSettings>): Promise<void> {
  const saved = await relay.put<VaultSettings>(`/admin/vault-ai/settings`, { account_id: accountId, ...patch }, { accountId });
  await qc.cancelQueries({ queryKey: vaultSettingsKey(accountId) });
  qc.setQueryData(vaultSettingsKey(accountId), {
    folder_price_final: saved.folder_price_final, standard_folders: saved.standard_folders,
    hide_standard_folders: saved.hide_standard_folders, solo_sequences: saved.solo_sequences,
  });
  if (patch.hide_standard_folders !== undefined || patch.standard_folders !== undefined) {
    await qc.invalidateQueries({ queryKey: internalFoldersKey(accountId) });
  }
  // Turning "Standard folders" on creates and fills the categories once; the vault rail only reads them. Not awaited:
  // the switch is saved either way. A mounted rail joins this sort and shows its error; else a failed sort leaves an
  // empty rail that syncs on its next mount.
  if (saved.standard_folders && (patch.standard_folders || patch.hide_standard_folders === false)) {
    syncStandardFolders(qc, accountId).catch((e) => console.warn("standard folders sort failed", e));
  }
}
