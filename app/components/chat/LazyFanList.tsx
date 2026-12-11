"use client";

import type { ComponentProps } from "react";

import { LG } from "@/hooks/useIsDesktop";
import { onIdle } from "@/lib/idle";
import { lazyModule, preloadQuietly, useLazyModuleState } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import type { FanList } from "./FanList";
import type { FanListButtons } from "./FanListButtons";

type FanListPaneModule = typeof import("./FanListPane");

export const fanListMod = lazyModule<FanListPaneModule>(() => import("./FanListPane"));
if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
  if (window.matchMedia(LG).matches) preloadQuietly(fanListMod);
  else onIdle(() => preloadQuietly(fanListMod), 2000);
}

export function preloadFanList(): void {
  preloadQuietly(fanListMod);
}

export function primeFanList(mod: FanListPaneModule): void {
  fanListMod.prime(mod);
}

export function LazyFanList({
  onOpenFan,
  onOpenOnlineFan,
  ...props
}: Omit<ComponentProps<typeof FanList>, "actions"> & {
  onOpenFan: ComponentProps<typeof FanListButtons>["onOpenFan"];
  onOpenOnlineFan: ComponentProps<typeof FanListButtons>["onOpenOnlineFan"];
}) {
  const { mod, failed, retry } = useLazyModuleState(fanListMod);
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
  const { FanList: List, FanListButtons: Buttons } = mod;
  return (
    <List
      {...props}
      actions={(rowAccountIds) => (
        <Buttons
          rowAccountIds={rowAccountIds}
          onOpenFan={onOpenFan}
          onOpenOnlineFan={onOpenOnlineFan}
        />
      )}
    />
  );
}
