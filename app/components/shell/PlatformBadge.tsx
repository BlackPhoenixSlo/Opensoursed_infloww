"use client";

import { useContext } from "react";

import {
  AllPlatformsContext, DEFAULT_PLATFORM, PLATFORM_NAME, accountPlatform, isPlatform, platformRow, type Platform,
} from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";

export function PlatformLogo({ platform, className }: { platform: Platform; className?: string }) {
  return (
    <svg
      aria-hidden
      data-testid={`platform-logo-${platform}`}
      viewBox="0 0 24 24"
      fill="none"
      className={cn("w-5 h-5 shrink-0", className)}
    >
      {platformRow(platform).logo.map(({ d, fill }) => <path key={d} d={d} fill={fill} />)}
    </svg>
  );
}

function creatorPlatformName(account: Pick<AccountMeta, "platform">): string | null {
  const platform = accountPlatform(account);
  return platform === DEFAULT_PLATFORM ? null : PLATFORM_NAME[platform];
}

const noPlatformName = () => null;

export function useCreatorPlatformName(): (account: Pick<AccountMeta, "platform">) => string | null {
  return useContext(AllPlatformsContext) ? creatorPlatformName : noPlatformName;
}

export function CreatorPlatformBadge({ account, always = false }: { account: Pick<AccountMeta, "platform">; always?: boolean }) {
  const scopedName = useCreatorPlatformName();
  const name = (always ? creatorPlatformName : scopedName)(account);
  if (!name) return null;
  const platform = accountPlatform(account);
  return (
    <>
      {isPlatform(platform) && <PlatformLogo platform={platform} className="h-3.5 w-3.5" />}
      <span className="sr-only">{` ${name}`}</span>
    </>
  );
}
