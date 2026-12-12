import { lazyModule } from "@/lib/lazyModule";

export const addCreatorModalMod = lazyModule(() => import("@/components/setup/AddCreatorModal"));
export const tableModalsMod = lazyModule(() => import("@/components/setup/AccountsTableModals"));
export const editModalMod = lazyModule(() => import("@/components/setup/EditCreatorModal"));
export const tagManagerMod = lazyModule(() => import("@/components/setup/TagManager"));
