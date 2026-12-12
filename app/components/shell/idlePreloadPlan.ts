import {
  chatSearchMod,
  chatSurfaceMod,
  emojiPopoverMod,
  fanDrawerMod,
  richTextEditorMod,
  templatePickerMod,
  vaultPickerMod,
} from "@/components/chat/chatChunks";
import { ppvSectionMod } from "@/components/chat/chatSurfaceChunks";
import { scriptsPopoverMod } from "@/components/chat/scriptsPopoverChunk";
import { massMessageComposerMod } from "@/components/compose/massMessageChunk";
import { addCreatorModalMod } from "@/components/setup/creatorChunks";
import { mobileDrawerMod } from "@/components/shell/shellChunks";
import {
  vaultExtrasMod,
  vaultImportMod,
  vaultItemModalMod,
  vaultSelectionBarMod,
  vaultSettingsMod,
  vaultVideoPreviewMod,
} from "@/components/vault/vaultChunks";
import { IDLE_DASHBOARD_ROUTES, POPOUT_MODE_ROUTES } from "@/lib/chatSlots";
import { chunkPreloadTask, routePreloadTask, type IdlePreloadTask } from "@/lib/idlePreload";
import { isPopoutRoute } from "@/lib/popoutRoute";
import type { Platform } from "@/lib/platform";

export interface IdlePreloadContext {
  pathname: string;
  chatterOnly: boolean;
  desktop: boolean;
  grantedPages: Set<string> | null;
  platform: Platform;
  prefetch: (href: string) => void;
}

const MESSAGES_PRO = "/messages-pro";
const VAULT_PRO = "/growth/vault-pro";
const SMART_MESSAGES = "/growth/smart-messages";
const SETTINGS_ACCOUNT = "/settings/account";
const CREATORS = "/creators";

export function buildIdlePreloadPlan(ctx: IdlePreloadContext): IdlePreloadTask[] {
  const { pathname, chatterOnly, desktop, grantedPages, platform, prefetch } = ctx;
  const tasks: IdlePreloadTask[] = [];
  const allowed = (href: string) => grantedPages === null || grantedPages.has(href);
  const addRoute = (href: string, priority: number, checkGrant = true) => {
    if (pathname === href) return;
    if (checkGrant && !allowed(href)) return;
    tasks.push(routePreloadTask(prefetch, href, priority));
  };
  const addChunk = (mod: Parameters<typeof chunkPreloadTask>[0], priority: number) => {
    tasks.push(chunkPreloadTask(mod, { priority }));
  };

  const popout = isPopoutRoute(pathname);
  if (!desktop && !popout) {
    addChunk(mobileDrawerMod, 1);
  }

  if (pathname === "/") {
    if (chatterOnly) {
      if (allowed(MESSAGES_PRO)) {
        addRoute(MESSAGES_PRO, 1);
        addChunk(chatSurfaceMod, 1);
        if (desktop) {
          addChunk(fanDrawerMod, 1);
          addChunk(vaultPickerMod, 1);
          addChunk(ppvSectionMod, 2);
          addChunk(chatSearchMod, 2);
          addChunk(emojiPopoverMod, 2);
          addChunk(richTextEditorMod, 2);
        }
      }
    } else {
      addRoute(VAULT_PRO, 1);
      addRoute(SETTINGS_ACCOUNT, 1, false);
      if (desktop) {
        for (const slot of IDLE_DASHBOARD_ROUTES) {
          if (!slot.onlyfansOnly || platform === "onlyfans") {
            addRoute(slot.href, 2);
          }
        }
        if (platform === "onlyfans") {
          addRoute(SMART_MESSAGES, 2);
        }
        addRoute(CREATORS, 2);
      }
    }
    return tasks;
  }

  if (pathname === MESSAGES_PRO || (pathname.startsWith(`${MESSAGES_PRO}/`) && !POPOUT_MODE_ROUTES.has(pathname))) {
    addChunk(ppvSectionMod, 2);
    addChunk(templatePickerMod, 2);
    addChunk(scriptsPopoverMod, 2);
    return tasks;
  }

  if (pathname === VAULT_PRO) {
    addChunk(vaultItemModalMod, 1);
    addChunk(vaultImportMod, 1);
    addChunk(vaultVideoPreviewMod, 2);
    if (desktop) {
      addChunk(vaultSelectionBarMod, 2);
      addChunk(vaultExtrasMod, 2);
      if (!chatterOnly) addChunk(vaultSettingsMod, 2);
    }
    return tasks;
  }

  if (pathname === SMART_MESSAGES) {
    addChunk(massMessageComposerMod, 1);
    return tasks;
  }

  if (pathname === CREATORS) {
    addChunk(addCreatorModalMod, 1);
    return tasks;
  }

  return tasks;
}
