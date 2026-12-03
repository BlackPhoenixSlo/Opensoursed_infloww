"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import type { ChatterFlatAccountDTO } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { ownerAccountsQuery, type AccountsResp } from "@/lib/ownerAccounts";
import type { AccountMeta } from "@/lib/relay";

type CanRow = Pick<AccountMeta, "platform" | "live_check">;

type AccountRows = {
  owner?: AccountsResp;
  chatter?: ChatterFlatAccountDTO[];
  isOwner: boolean;
};

export function useAccountRows(): AccountRows {
  const user = useOptionalUser()?.user;
  const { data: owner } = useQuery<AccountsResp>({ ...ownerAccountsQuery(user?.user_id), enabled: false });
  const { data: chatter } = useQuery<ChatterFlatAccountDTO[]>({ ...chatterAccountsQuery, enabled: false });
  const isOwner = !!user;
  return useMemo(() => ({ owner, chatter, isOwner }), [owner, chatter, isOwner]);
}

export function useAccountRow(accountId: string | null | undefined): CanRow | null | undefined {
  return findAccountRow(useAccountRows(), accountId);
}

export function findAccountRow({ owner, chatter, isOwner }: AccountRows, accountId: string | null | undefined): CanRow | null | undefined {
  if (!accountId) return null;
  if (isOwner) {
    if (!owner) return undefined;
    return owner.accounts?.find((x) => x.id === accountId) ?? owner.watchers?.find((x) => x.id === accountId) ?? null;
  }
  if (!chatter) return undefined;
  const r = chatter.find((x) => x.account_id === accountId);
  return r?.platform === undefined ? null : { platform: r.platform };
}
