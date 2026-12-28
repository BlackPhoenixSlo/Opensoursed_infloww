"use client";

import { useQuery } from "@tanstack/react-query";

import { useAccountLabel } from "@/hooks/useAccounts";
import { ofMeQuery } from "@/lib/ofMe";

export function StandInHint({ accountId, testId }: { accountId: string; testId: string }) {
  const nickname = useAccountLabel(accountId);
  const name = useQuery(ofMeQuery(accountId)).data?.name || nickname;
  return (
    <div className="shrink-0 px-6 py-1.5 text-xs text-fg-dim border-b border-border" data-testid={testId}>
      Showing {name}, pick a model to switch
    </div>
  );
}
