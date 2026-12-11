"use client";

import type { ComponentProps } from "react";
import { ArrowLeft } from "lucide-react";

import { Skeleton } from "@/components/ui/Skeleton";
import { lazyModule, preloadQuietly, useLazyModuleState } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import type { ChatSurface } from "./ChatSurface";

type ChatSurfaceModule = typeof import("./ChatSurface");

export const chatSurfaceMod = lazyModule<ChatSurfaceModule>(() => import("./ChatSurface"));

export function preloadChatSurface(): void {
  preloadQuietly(chatSurfaceMod);
}

export function primeChatSurface(mod: ChatSurfaceModule): void {
  chatSurfaceMod.prime(mod);
}

export function LazyChatSurface(props: ComponentProps<typeof ChatSurface>) {
  const { mod, failed, retry } = useLazyModuleState(chatSurfaceMod);
  if (!mod) return <ChatSurfaceSkeleton onBack={props.onBack} onRetry={failed ? retry : undefined} />;
  return <mod.ChatSurface {...props} />;
}

function ChatSurfaceSkeleton({ onBack, onRetry }: { onBack?: () => void; onRetry?: () => void }) {
  return (
    <div role="status" aria-label={onRetry ? "Chat didn't load" : "Loading chat"} className="flex flex-col flex-1 h-full min-h-0 min-w-0 bg-bg overflow-hidden">
      <div className={cn(MP.chatHeader.bar, "flex items-center bg-[var(--inf-pane,var(--color-panel))] border-[var(--inf-rule,var(--color-border))]")}>
        {onBack && (
          <button
            type="button"
            onClick={onBack}
            className={cn(MP.chatHeader.backButton, "lg:hidden grid place-items-center text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
            title="Back to chat list"
            aria-label="Back"
          >
            <ArrowLeft aria-hidden className={MP.chatHeader.back} />
          </button>
        )}
        <div className="flex items-center gap-3">
          <Skeleton className="size-9 shrink-0 rounded-full" />
          <div className="flex flex-col gap-1.5">
            <Skeleton className="h-4 w-32" />
            <Skeleton className="h-2.5 w-20" />
          </div>
        </div>
      </div>
      {onRetry ? (
        <div className="flex-1 min-h-0 flex flex-col items-center justify-center gap-3 p-4 text-sm text-fg-dim">
          <p>Chat didn&apos;t load.</p>
          <button type="button" onClick={onRetry} className="h-8 px-3 rounded-md border border-border text-fg hover:bg-bg-elev-1">
            Retry
          </button>
        </div>
      ) : (
      <div className="flex-1 min-h-0 flex flex-col justify-end gap-3 p-4">
        <Skeleton className="h-9 w-2/5 rounded-2xl" />
        <Skeleton className="h-9 w-1/3 self-end rounded-2xl" />
        <Skeleton className="h-14 w-1/2 rounded-2xl" />
        <Skeleton className="h-9 w-1/4 self-end rounded-2xl" />
      </div>
      )}
      <div className="border-t border-[var(--inf-rule,var(--color-border))] p-3">
        <Skeleton className="h-10 w-full rounded-lg" />
      </div>
    </div>
  );
}
