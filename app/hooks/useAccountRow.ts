"use client";

import { hashKey, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef } from "react";

import type { ChatterFlatAccountDTO } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { ownerAccountsQuery, type AccountsResp } from "@/lib/ownerAccounts";
import { canAccount, type Capability } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";

type CanRow = Pick<AccountMeta, "platform" | "live_check">;
type Row = CanRow | null | undefined;
type RosterData = AccountsResp | ChatterFlatAccountDTO[];

export type RosterSource = { kind: "owner"; userId: string | undefined } | { kind: "chatter" } | { kind: "pending" };
export type RosterSourceLike = RosterSource | (() => RosterSource);

const resolveSource = (s: RosterSourceLike): RosterSource => (typeof s === "function" ? s() : s);

export function useRosterSource(): RosterSource {
  const ctx = useOptionalUser();
  const user = ctx?.user;
  const kind = user ? "owner" : ctx?.loading ? "pending" : "chatter";
  const userId = user?.user_id;
  return useMemo(() => (kind === "owner" ? { kind, userId } : { kind }), [kind, userId]);
}

const sourceWatchers = new WeakMap<QueryClient, Set<() => void>>();
function watchersOf(qc: QueryClient): Set<() => void> {
  let w = sourceWatchers.get(qc);
  if (!w) sourceWatchers.set(qc, (w = new Set()));
  return w;
}

export function useRosterRef(): () => RosterSource {
  const qc = useQueryClient();
  const src = useRosterSource();
  const ref = useRef(src);
  useEffect(() => {
    if (ref.current === src) return;
    ref.current = src;
    for (const recheck of [...watchersOf(qc)]) recheck();
  }, [qc, src]);
  return useCallback(() => ref.current, []);
}

function rosterQuery(src: RosterSource) {
  return src.kind === "chatter" ? chatterAccountsQuery : ownerAccountsQuery(src.kind === "owner" ? src.userId : undefined);
}

export function rosterKey(src: RosterSource): readonly unknown[] {
  return rosterQuery(src).queryKey;
}

export function rowIn(src: RosterSource, data: RosterData | undefined, accountId: string): Row {
  if (!data || src.kind === "pending") return undefined;
  if (src.kind === "owner") {
    const owner = data as AccountsResp;
    return owner.accounts?.find((x) => x.id === accountId) ?? owner.watchers?.find((x) => x.id === accountId) ?? null;
  }
  const r = (data as ChatterFlatAccountDTO[]).find((x) => x.account_id === accountId);
  return r ? { platform: r.platform ?? null } : null;
}

export function useAccountRows(): (accountId: string | null | undefined) => Row {
  const src = useRosterSource();
  const { data } = useQuery<RosterData>({ ...rosterQuery(src), enabled: false });
  return useCallback((accountId) => (accountId ? rowIn(src, data, accountId) : null), [src, data]);
}

export function cachedAccountRow(qc: QueryClient, src: RosterSource, accountId: string): Row {
  return rowIn(src, qc.getQueryData<RosterData>(rosterKey(src)), accountId);
}

export function useAccountRow(accountId: string | null | undefined): Row {
  return useAccountRows()(accountId);
}

export function rowCan(row: Row, cap: Capability): boolean | undefined {
  return row === undefined ? undefined : !!row && canAccount(row, cap);
}

export function useAccountCan(accountId: string | null | undefined, cap: Capability): boolean | undefined {
  return rowCan(useAccountRow(accountId), cap);
}

export const rosterSettled = (row: Row): boolean => row !== undefined;
export const rosterHasRow = (row: Row): boolean => !!row;

export function waitAccountRow(
  qc: QueryClient, source: RosterSourceLike, accountId: string, ready: (row: Row) => boolean, waitMs: number,
): Promise<Row> {
  const now = cachedAccountRow(qc, resolveSource(source), accountId);
  if (ready(now)) return Promise.resolve(now);
  return new Promise((resolve) => {
    const watchers = watchersOf(qc);
    const done = (row: Row) => {
      clearTimeout(timer);
      off();
      watchers.delete(recheck);
      resolve(row);
    };
    const recheck = () => {
      const row = cachedAccountRow(qc, resolveSource(source), accountId);
      if (ready(row)) done(row);
    };
    const off = qc.getQueryCache().subscribe(({ query }) => {
      const src = resolveSource(source);
      if (src.kind !== "pending" && query.queryHash === hashKey(rosterKey(src))) recheck();
    });
    watchers.add(recheck);
    const timer = setTimeout(() => done(undefined), waitMs);
  });
}
