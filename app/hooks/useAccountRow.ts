"use client";

import { useQuery } from "@tanstack/react-query";

import type { ChatterFlatAccountDTO } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { ownerAccountsQuery, type AccountsResp } from "@/lib/ownerAccounts";
import type { AccountMeta } from "@/lib/relay";

type CanRow = Pick<AccountMeta, "platform" | "live_check">;

export function useAccountRow(accountId: string | null | undefined): CanRow | null {
  const user = useOptionalUser()?.user;
  const owner = useQuery<AccountsResp>({ ...ownerAccountsQuery(user?.user_id), enabled: false }).data;
  const chatter = useQuery<ChatterFlatAccountDTO[]>({ ...chatterAccountsQuery, enabled: false }).data;
  if (!accountId) return null;
  if (user) {
    return owner?.accounts?.find((x) => x.id === accountId) ?? owner?.watchers?.find((x) => x.id === accountId) ?? null;
  }
  const r = chatter?.find((x) => x.account_id === accountId);
  return r?.platform === undefined ? null : { platform: r.platform };
}
