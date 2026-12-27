"use client";

import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import { onIdle, onUserInput } from "@/lib/idle";
import { relay } from "@/lib/relay";
import { setVaultHistory, type FanVaultHistoryResp } from "./useFanVaultHistory";
import { IDLE_INTERRUPTS, PREFETCH_IDLE_TIMEOUT_MS, PREFETCH_QUIET_MS } from "./useUnreadMessagesPrefetch";

export const BOUGHT_RETRY_MS = 10 * 60_000;

export interface OpenChat {
  accountId: string;
  fanId: FanId;
}

const keyOf = (c: OpenChat) => `${c.accountId}:${c.fanId}`;

export function boughtTargets(
  selected: OpenChat | null, tabs: readonly OpenChat[], allowed: (accountId: string) => boolean,
): OpenChat[] {
  const byKey = new Map<string, OpenChat>();
  for (const c of [...(selected ? [selected] : []), ...[...tabs].reverse()]) {
    if (!byKey.has(keyOf(c)) && allowed(c.accountId)) byKey.set(keyOf(c), c);
  }
  return [...byKey.values()];
}

export function useIdleFanBought(targets: readonly OpenChat[]): void {
  const qc = useQueryClient();
  const latest = useRef(targets);
  latest.current = targets;
  const tried = useRef(new Map<string, number>());
  const rearm = useRef(() => {});
  const signature = targets.map(keyOf).join(",");

  useEffect(() => {
    let live = true;
    let running = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cancelIdle = () => {};
    const unmounted = new AbortController();

    const nextDue = () => {
      let next: { chat: OpenChat; at: number } | null = null;
      for (const chat of latest.current) {
        const at = (tried.current.get(keyOf(chat)) ?? -Infinity) + BOUGHT_RETRY_MS;
        if (!next || at < next.at) next = { chat, at };
      }
      return next;
    };
    const arm = () => {
      clearTimeout(timer);
      cancelIdle();
      const next = nextDue();
      if (!live || running || document.hidden || !next) return;
      timer = setTimeout(() => {
        cancelIdle = onIdle(() => void check(), PREFETCH_IDLE_TIMEOUT_MS);
      }, Math.max(PREFETCH_QUIET_MS, next.at - Date.now()));
    };
    const check = async () => {
      const next = nextDue();
      if (!live || running || !next || next.at > Date.now()) return arm();
      const { accountId, fanId } = next.chat;
      running = true;
      tried.current.set(keyOf(next.chat), Date.now());
      const resp = await relay.post<{ history?: Partial<FanVaultHistoryResp> | null } | undefined>(
        "/admin/vault/fan-history/sync",
        { account_id: accountId, fan_id: fanId, bought_only: true },
        { accountId, priority: "background" },
        unmounted.signal,
      ).catch(() => undefined);
      if (live) await setVaultHistory(qc, accountId, fanId, resp?.history);
      running = false;
      arm();
    };

    const unlisten = onUserInput(arm, IDLE_INTERRUPTS);
    document.addEventListener("visibilitychange", arm);
    rearm.current = arm;
    arm();
    return () => {
      live = false;
      rearm.current = () => {};
      clearTimeout(timer);
      cancelIdle();
      unmounted.abort();
      unlisten();
      document.removeEventListener("visibilitychange", arm);
    };
  }, [qc]);

  useEffect(() => { rearm.current(); }, [signature]);
}
