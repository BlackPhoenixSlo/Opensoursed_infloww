import { lazyModule } from "@/lib/lazyModule";

export const chatActionsMenuMod = lazyModule(() => import("./ChatActionsMenu"));
export const fanAvatarMenuMod = lazyModule(() => import("./AvatarMenu"));
export const gifPickerStripMod = lazyModule(() => import("./GifPicker"));
export const ppvSectionMod = lazyModule(() => import("./ComposerPpvSection"));
