"use client";


import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  keepPreviousData,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { clearIdentityMemory, identityKey, useOptionalUser, wipeIdentityStorage } from "@/contexts/UserContext";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import type { Freshness } from "@/lib/creatorFreshness";
import { claimTabDrafts, isOthersTab } from "@/lib/draftOwner";
import { clearInline, takeInline } from "@/lib/inlineBoot";
import { CHATTER_ME_PATH } from "@/lib/bootPaths";
import { forgetPush } from "@/lib/webPush";
import { AUTH_SNAPSHOT_KEY, broadcastAuthChange, onAuthChange } from "@/lib/authSnapshot";
import { setPerfIdentity, suspendSseIdentity } from "@/lib/perfIdentity";
import { isTwoFactorChallenge, postAuthJSON, TwoFactorRequired, type TwoFactorChallenge } from "@/lib/twoFactor";
import { hardNavFor } from "@/lib/reloadCause";

export interface ChatterOwnerAccountDTO {
  account_id: string;
  nickname: string | null;
  color: string | null;
}

export interface ChatterOwnerDTO {
  user_id: string;
  username: string;
  accounts: ChatterOwnerAccountDTO[];
}

export interface ChatterMeDTO {
  chatter_id: string;
  username: string;
  display_name: string | null;
  color: string | null;
  owners: ChatterOwnerDTO[];
  created_at?: string | null;
}

export interface ChatterFlatAccountDTO {
  account_id: string;
  nickname: string | null;
  color: string | null;
  owner_id: string;
  owner_username: string;
  /** Session dead: automations paused; the picker must not show a parked model as normal. */
  session_dead_at?: string | null;
  session_dead_reason?: string | null;
  in_reports: boolean | null;
  is_active: boolean;
  role?: "watcher" | null;
  platform?: string | null;
  freshness?: Freshness;
  cell_stale?: boolean;
  cell_actor?: string;
  role_unknown?: boolean;
}

interface ChatterContextValue {
  chatter: ChatterMeDTO | null;
  accounts: ChatterFlatAccountDTO[];
  groupedAccounts: ChatterOwnerDTO[];
  loading: boolean;
  held: boolean;
  unreachable: boolean;
  reprobe: () => void;
  login: (username: string, password: string) => Promise<ChatterMeDTO>;
  register: (
    username: string,
    password: string,
    token: string,
    displayName?: string,
  ) => Promise<ChatterMeDTO>;
  logout: () => Promise<void>;
}

const ChatterContext = createContext<ChatterContextValue | null>(null);

function isChatterSelfKey(key: readonly unknown[]): boolean {
  return key.length === 2 && key[0] === "chatter" && key[1] === "self";
}

function wipeNonChatterMemory(queryClient: ReturnType<typeof useQueryClient>) {
  clearIdentityMemory();
  // Cancel in-flight queries so stale payloads don't re-seed after the clear; the sync setQueryData seed survives.
  try {
    queryClient.cancelQueries({
      predicate: (q) => !isChatterSelfKey(q.queryKey),
    });
  } catch { }
  // Keep the chatter family: login() seeds it first and removing it would null it, flashing Landing before the next notification.
  try {
    queryClient.removeQueries({
      predicate: (q) => !isChatterSelfKey(q.queryKey),
    });
  } catch { }
}

function wipeNonChatterCaches(queryClient: ReturnType<typeof useQueryClient>) {
  wipeNonChatterMemory(queryClient);
  void wipeIdentityStorage();
}

export function ChatterProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const authGenRef = useRef(0);
  const [liveConfirmed, setLiveConfirmed] = useState(false);

  const meQ = useQuery<ChatterMeDTO | null>({
    queryKey: ["chatter", "self"],
    queryFn: async ({ signal }) => {
      const gen = authGenRef.current;
      const inline = takeInline(CHATTER_ME_PATH);
      const r = (inline && await inline) ?? await fetch(CHATTER_ME_PATH, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal,
      });
      if (gen !== authGenRef.current) throw new DOMException("Stale auth probe", "AbortError");
      if (r.status === 401) {
        setLiveConfirmed(true);
        return null;
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const body = (await r.json()) as ChatterMeDTO | null;
      if (gen !== authGenRef.current) throw new DOMException("Stale auth probe", "AbortError");
      setLiveConfirmed(true);
      return body && body.chatter_id ? body : null;
    },
    staleTime: 5 * 60_000,
    placeholderData: keepPreviousData,
    refetchOnMount: "always",
  });

  const accountsQ = useQuery({
    ...chatterAccountsQuery,
    staleTime: 5 * 60_000,
    placeholderData: keepPreviousData,
    enabled: !!meQ.data,
  });

  const chatter = meQ.data ?? null;
  const accounts = chatter ? (accountsQ.data ?? []) : [];
  const groupedAccounts = chatter?.owners ?? [];
  const chatterId = chatter?.chatter_id ?? null;
  const prevChatterIdRef = useRef<string | null>(null);
  const chatterConfirmed = liveConfirmed && !meQ.isPlaceholderData;
  const owner = useOptionalUser();
  const ownerKey = identityKey(owner?.user ?? null);
  const ownerPending = owner?.boot === "probing";
  const settled = !!ownerKey || (!ownerPending && chatterConfirmed);
  const who = ownerKey ? `u:${ownerKey}` : chatterId ? `c:${chatterId}` : null;
  const [shownTo, setShownTo] = useState<string | null>(null);
  // Someone else's tab opens only after the claim below: a screen mounted in the commit that wipes has already read their drafts.
  const held = isOthersTab(who) && (settled
    ? !shownTo
    : shownTo !== who && (ownerPending || (!chatterConfirmed && meQ.fetchStatus !== "paused" && !meQ.isError)));
  // No deps: signing in again as the same person drops the stamp without changing the principal.
  useLayoutEffect(() => {
    if (chatterConfirmed) {
      if (prevChatterIdRef.current && prevChatterIdRef.current !== chatterId) wipeNonChatterMemory(queryClient);
      prevChatterIdRef.current = chatterId;
    }
    if (settled) claimTabDrafts(who, () => wipeNonChatterMemory(queryClient));
    setShownTo(settled || !held ? who : null);
  });
  useEffect(() => {
    setPerfIdentity("chatter", chatterId, null, chatterConfirmed);
  }, [chatterId, chatterConfirmed]);

  useEffect(() => {
    const refresh = () => {
      clearInline();
      authGenRef.current += 1;
      suspendSseIdentity();
      setLiveConfirmed(false);
      void queryClient.cancelQueries({ queryKey: ["chatter", "self"], exact: true }).then(() =>
        queryClient.invalidateQueries({ queryKey: ["chatter", "self"], exact: true, refetchType: "active" }),
      );
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === AUTH_SNAPSHOT_KEY || e.key === null) refresh();
    };
    const offAuth = onAuthChange(refresh);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("storage", onStorage);
      offAuth();
    };
  }, [queryClient]);

  const reprobe = useCallback(() => {
    void queryClient.resetQueries({ queryKey: ["chatter", "self"], exact: true });
  }, [queryClient]);

  const login = useCallback(async (username: string, password: string) => {
    const dto = await postAuthJSON<ChatterMeDTO | TwoFactorChallenge>("/chatter/login", { username, password });
    if (isTwoFactorChallenge(dto)) throw new TwoFactorRequired(dto);
    // Seed BEFORE wiping the rest; the reverse order needed a manual refresh.
    authGenRef.current += 1;
    queryClient.setQueryData(["chatter", "self"], dto);
    prevChatterIdRef.current = dto.chatter_id;
    wipeNonChatterCaches(queryClient);
    setLiveConfirmed(true);
    setPerfIdentity("chatter", dto.chatter_id, null, true);
    broadcastAuthChange();
    return dto;
  }, [queryClient]);

  const register = useCallback(
    async (username: string, password: string, token: string, displayName?: string) => {
      const url = `/chatter/register?token=${encodeURIComponent(token)}`;
      const dto = await postAuthJSON<ChatterMeDTO | TwoFactorChallenge>(url, {
        username, password, display_name: displayName,
      });
      if (isTwoFactorChallenge(dto)) throw new TwoFactorRequired(dto);
      authGenRef.current += 1;
      queryClient.setQueryData(["chatter", "self"], dto);
      prevChatterIdRef.current = dto.chatter_id;
      wipeNonChatterCaches(queryClient);
      setLiveConfirmed(true);
      setPerfIdentity("chatter", dto.chatter_id, null, true);
      broadcastAuthChange();
      return dto;
    },
    [queryClient],
  );

  const logout = useCallback(async () => {
    await forgetPush();
    try { await postAuthJSON<unknown>("/chatter/logout", {}); } catch { }
    authGenRef.current += 1;
    clearIdentityMemory();
    try { queryClient.cancelQueries(); } catch { }
    try { queryClient.clear(); } catch { }
    queryClient.setQueryData(["chatter", "self"], null);
    queryClient.setQueryData(chatterAccountsQuery.queryKey, []);
    prevChatterIdRef.current = null;
    setLiveConfirmed(false);
    setPerfIdentity("chatter", null, null, false);
    broadcastAuthChange();
    // The snapshot delete must commit before the navigation tears the page down.
    await wipeIdentityStorage();
    // Hard navigate via replace(): a setState-only path lost a race with meQ's refetch, which resurfaced the previous chatter.
    if (typeof window !== "undefined") {
      hardNavFor("logout", "/");
    }
  }, [queryClient]);

  const unreachable = meQ.isError && !chatter;

  const value = useMemo<ChatterContextValue>(() => ({
    chatter,
    accounts,
    groupedAccounts,
    loading: meQ.isLoading || held,
    held,
    unreachable,
    reprobe,
    login,
    register,
    logout,
  }), [chatter, accounts, groupedAccounts, meQ.isLoading, held, unreachable, reprobe, login, register, logout]);

  return <ChatterContext.Provider value={value}>{children}</ChatterContext.Provider>;
}

export function useChatter(): ChatterContextValue {
  const ctx = useContext(ChatterContext);
  if (!ctx) throw new Error("useChatter called outside <ChatterProvider>");
  return ctx;
}

export function useOptionalChatter(): ChatterContextValue | null {
  return useContext(ChatterContext);
}
