"use client";

import { RefreshCw } from "lucide-react";

import { IfButton } from "@/components/ui/infloww";
import { cn } from "@/lib/utils";
import { copyPlatformName } from "@/lib/platform";

export const reloadFoldersTitle = (platform: string) => `Load folders again from ${platform}`;

export function FolderRefreshButton({ refresh, fetching, failed, platform = copyPlatformName(null) }: {
  refresh: () => unknown; fetching: boolean; failed: boolean; platform?: string;
}) {
  return (
    <>
      <IfButton
        variant="link"
        onClick={() => void refresh()}
        disabled={fetching}
        title={reloadFoldersTitle(platform)}
        className="h-5 gap-1.5 font-normal"
      >
        <RefreshCw className={cn("h-3.5 w-3.5", fetching && "animate-spin")} aria-hidden />
        refresh
      </IfButton>
      {failed && !fetching && <span role="alert" className="text-xs text-err">Could not load folders.</span>}
    </>
  );
}
