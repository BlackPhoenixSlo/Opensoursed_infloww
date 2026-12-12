import { lazyModule } from "@/lib/lazyModule";

export const chatSurfaceMod = lazyModule(() => import("./ChatSurface"));
export const vaultPickerMod = lazyModule(() => import("./VaultPicker"));
export const fanDrawerMod = lazyModule(() => import("./FanDrawer"));
export const chatSearchMod = lazyModule(() => import("./ChatSearch"));
export const emojiPopoverMod = lazyModule(() => import("./EmojiPickerPopover"));
export const chatGalleryMod = lazyModule(() => import("./ChatGallery"));
export const richTextEditorMod = lazyModule(() => import("@/components/ui/OfRichTextEditor"));
export const templatePickerMod = lazyModule(() => import("./TemplatePicker"));
