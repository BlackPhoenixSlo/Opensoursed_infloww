import { lazyModule } from "@/lib/lazyModule";

export const vaultPickerMod = lazyModule(() => import("./VaultPicker"));
export const fanDrawerMod = lazyModule(() => import("./FanDrawer"));
export const chatSearchMod = lazyModule(() => import("./ChatSearch"));
export const emojiPopoverMod = lazyModule(() => import("./EmojiPickerPopover"));
export const chatGalleryMod = lazyModule(() => import("./ChatGallery"));
export const chatActionsMenuMod = lazyModule(() => import("./ChatActionsMenu"));
export const fanAvatarMenuMod = lazyModule(() => import("./AvatarMenu"));
export const richTextEditorMod = lazyModule(() => import("@/components/ui/OfRichTextEditor"));
export const gifPickerStripMod = lazyModule(() => import("./GifPicker"));
export const ppvSectionMod = lazyModule(() => import("./ComposerPpvSection"));
