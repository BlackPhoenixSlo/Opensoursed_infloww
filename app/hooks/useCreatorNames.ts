"use client";

import { useMemo } from "react";

import { useAccounts } from "@/hooks/useAccounts";

export function useCreatorNames(): Map<string, string> {
  const all = useAccounts().data?.accounts;
  return useMemo(() => new Map((all ?? []).map((a) => [a.id, a.nickname || a.name || a.id])), [all]);
}
