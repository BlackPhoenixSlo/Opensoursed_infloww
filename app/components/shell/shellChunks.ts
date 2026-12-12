import { lazyModule } from "@/lib/lazyModule";

export const mobileDrawerMod = lazyModule(() => import("@/components/shell/MobileSidebarDrawer"));
export const bellPanelMod = lazyModule(() => import("@/components/NotificationBellPanel"));
export const confirmModalMod = lazyModule(() => import("@/components/ui/IfConfirmModal"));
export const clockConfirmMod = lazyModule(() => import("@/components/shifts/ClockConfirmDialog"));
export const clockDialogMod = lazyModule(() => import("@/components/shifts/ClockDialog"));
