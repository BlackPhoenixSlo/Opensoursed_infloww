"use client";

import { accountPlatform, can, canAccount, useFallbackPlatform, type Capability, type AccountPlatform } from "@/lib/platform";

import { useAccountRow } from "./useAccountRow";

export function useAccountPlatform(accountId: string | null | undefined): AccountPlatform | null {
  const row = useAccountRow(accountId);
  return row ? accountPlatform(row) : null;
}

export function useCan(accountId: string | null | undefined, cap: Capability): boolean {
  const row = useAccountRow(accountId);
  return !!row && canAccount(row, cap);
}

// D7 keeps OnlyFans toolbar and mass controls visible while the Creator roster loads.
export function useCanOrFallback(accountId: string | null | undefined, cap: Capability): boolean {
  const fallback = useFallbackPlatform();
  const row = useAccountRow(accountId);
  return canOrFallback(accountId ? row : undefined, fallback, cap);
}

export function canOrFallback(
  row: ReturnType<typeof useAccountRow>, fallback: AccountPlatform, cap: Capability,
): boolean {
  return row === undefined ? can(fallback, cap) : row !== null && canAccount(row, cap);
}
