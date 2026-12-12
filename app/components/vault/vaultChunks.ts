import { lazyModule } from "@/lib/lazyModule";

export const vaultImportMod = lazyModule(() => import("@/components/vault/VaultImportCard"));
export const vaultExtrasMod = lazyModule(() => import("@/components/vault/VaultExtrasTools"));
export const vaultSettingsMod = lazyModule(() => import("@/components/vault/VaultSettingsSwitches"));
export const vaultSelectionBarMod = lazyModule(() => import("@/components/vault/VaultSelectionBar"));
export const vaultItemModalMod = lazyModule(() => import("@/components/vault/VaultItemModal"));
export const vaultVideoPreviewMod = lazyModule(() => import("@/components/chat/VaultVideoPreview"));
export const vaultDupesMod = lazyModule(() => import("@/components/vault/VaultDuplicatesModal"));
export const vaultPackPickerMod = lazyModule(() => import("@/components/vault/VaultPackPickerModal"));
export const vaultFlagsReviewMod = lazyModule(() => import("@/components/vault/VaultFlagsReviewModal"));
export const vaultAiFoldersMod = lazyModule(() => import("@/components/vault/VaultAiFoldersModal"));
export const vaultInternalFoldersMod = lazyModule(() => import("@/components/vault/VaultInternalFoldersModal"));
