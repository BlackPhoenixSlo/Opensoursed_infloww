"use client";

import { memo, useCallback, type ComponentProps } from "react";

import { LG } from "@/hooks/useIsDesktop";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { lazyModule, preloadQuietly, useLazyModuleState } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import type { FanList } from "./FanList";
import type { FanListButtons } from "./FanListButtons";

type FanListPaneModule = typeof import("./FanListPane");

export const fanListMod = lazyModule<FanListPaneModule>(() => import("./FanListPane"));
export function warmFanList(): (() => void) | undefined {
  if (typeof window.matchMedia !== "function") return;
  if (!window.matchMedia(LG).matches) return enqueueIdleChunks([fanListMod], 2);
  preloadQuietly(fanListMod);
}

export function preloadFanList(): void {
  preloadQuietly(fanListMod);
}

export const LazyFanList = memo(function LazyFanList({
  onOpenFan,
  onOpenOnlineFan,
  ...props
}: Omit<ComponentProps<typeof FanList>, "actions"> & {
  onOpenFan: ComponentProps<typeof FanListButtons>["onOpenFan"];
  onOpenOnlineFan: ComponentProps<typeof FanListButtons>["onOpenOnlineFan"];
}) {
  const { mod, failed, retry } = useLazyModuleState(fanListMod);
  const renderActions = useCallback(
    (rowAccountIds: readonly string[]) => (
      mod ? (
        <mod.FanListButtons
          rowAccountIds={rowAccountIds}
          onOpenFan={onOpenFan}
          onOpenOnlineFan={onOpenOnlineFan}
        />
      ) : null
    ),
    [mod, onOpenFan, onOpenOnlineFan],
  );
  if (!mod) {
    return (
      <div role="status" aria-label={failed ? "Chats didn't load" : "Loading chats"} className="flex flex-col h-full min-h-0">
        {failed && (
          <button type="button" onClick={retry} className={cn(MP.fanList.empty, "text-accent underline self-start")}>
            Retry
          </button>
        )}
      </div>
    );
  }
  const { FanList: List } = mod;
  return <List {...props} actions={renderActions} />;
});
