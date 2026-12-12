"use client";

import { useMemo } from "react";

import { useIsChatterOnly } from "@/components/shell/useIsChatterOnly";
import { useAppliedSettings } from "@/lib/appliedSettings";
import { useLazyModule } from "@/lib/lazyModule";
import { navDataMod } from "@/lib/navDataLazy";
import type { ActionName } from "@/lib/permissionActions";

export function useGrantedPages(enabled = true): Set<string> | null {
  const chatterOnly = useIsChatterOnly();
  const permissions = useAppliedSettings().data?.permissions;
  const pages = permissions?.pages;
  const optIn = permissions?.opt_in;
  const nav = useLazyModule(navDataMod, enabled && chatterOnly);
  return useMemo(() => {
    if (!enabled) return null;
    if (!chatterOnly) return pages ? new Set(pages) : null;
    if (!nav) return new Set();
    return nav.sessionGrantedPages(true, { pages, opt_in: optIn });
  }, [enabled, chatterOnly, pages, optIn, nav]);
}

export function useActionAllowed(action: ActionName): boolean {
  const denied = useAppliedSettings().data?.permissions?.denied_actions;
  // The Relay cannot tell which page sent a request, so any <page>#<action> denies it.
  return !denied?.some((key) => key.endsWith(`#${action}`));
}
