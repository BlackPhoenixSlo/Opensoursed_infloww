"use client";

import { useAccountPlatform } from "@/hooks/useCan";
import { useFallbackPlatform, type AccountPlatform } from "@/lib/platform";

export function usePricePlatform(accountId: string | null | undefined): AccountPlatform {
  const platform = useAccountPlatform(accountId);
  const fallback = useFallbackPlatform();
  return platform ?? fallback;
}
