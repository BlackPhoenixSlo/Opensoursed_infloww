"use client";

import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import { afterDelayThenIdle, IDLE_INTERRUPTS, onUserInput, PREFETCH_QUIET_MS } from "@/lib/idle";
import { relay } from "@/lib/relay";
import { setVaultHistory, type FanVaultHistoryResp } from "./useFanVaultHistory";

export const BOUGHT_OPEN_MS = 3_000;
export const BOUGHT_RETRY_MS = 10 * 60_000;
export const BOUGHT_ANSWERED_MS = 24 * 60 * 60_000;
export const BOUGHT_BUSY_MS = 3_000;
export const BOUGHT_PARALLEL = 4;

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

export function useIdleFanBought(selected: OpenChat | null, targets: readonly OpenChat[]): void {
  const qc = useQueryClient();
  const selectedKey = selected ? keyOf(selected) : null;
  const latest = useRef({ targets, selectedKey });
  latest.current = { targets, selectedKey };
  const openedAt = useRef(0);
  const due = useRef(new Map<string, number>());
  const rearm = useRef(() => {});
  const signature = targets.map(keyOf).join(",");

  useEffect(() => { openedAt.current = Date.now(); }, [selectedKey]);

  useEffect(() => {
    let live = true;
    let quietAt = Date.now() + PREFETCH_QUIET_MS;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cancelIdle = () => {};
    const running = new Set<string>();
    const tabsFrom = new Map<string, number>();
    const unmounted = new AbortController();

    const pick = () => {
      let next: { chat: OpenChat; open: boolean; at: number } | null = null;
      for (const chat of latest.current.targets) {
        const open = keyOf(chat) === latest.current.selectedKey;
        if (running.has(chat.accountId) || running.size >= BOUGHT_PARALLEL - (open ? 0 : 1)) continue;
        const at = Math.max(
          due.current.get(keyOf(chat)) ?? 0,
          open ? openedAt.current + BOUGHT_OPEN_MS : Math.max(quietAt, tabsFrom.get(chat.accountId) ?? 0),
        );
        if (!next || at < next.at) next = { chat, open, at };
      }
      return next;
    };
    const arm = () => {
      clearTimeout(timer);
      cancelIdle();
      const next = live && !document.hidden ? pick() : null;
      if (!next) return;
      const run = () => void check(next.chat);
      const delay = Math.max(0, next.at - Date.now());
      if (next.open) timer = setTimeout(run, delay);
      else cancelIdle = afterDelayThenIdle(delay, run);
    };
    const check = async (chat: OpenChat) => {
      const { accountId, fanId } = chat;
      running.add(accountId);
      due.current.set(keyOf(chat), Date.now() + BOUGHT_RETRY_MS);
      arm();
      const resp = await relay.post<{ history?: Partial<FanVaultHistoryResp> | null; synced?: boolean; cached?: boolean; busy?: boolean } | undefined>(
        "/admin/vault/fan-history/sync",
        { account_id: accountId, fan_id: fanId, bought_only: true },
        { accountId, priority: "background" },
        unmounted.signal,
      ).catch(() => undefined);
      if (live) await setVaultHistory(qc, accountId, fanId, resp?.history);
      if (resp?.busy) due.current.set(keyOf(chat), Date.now() + BOUGHT_BUSY_MS * (1 + Math.random()));
      else if (resp?.synced || resp?.cached) due.current.set(keyOf(chat), Date.now() + BOUGHT_ANSWERED_MS);
      running.delete(accountId);
      tabsFrom.set(accountId, Date.now() + PREFETCH_QUIET_MS);
      arm();
    };
    const onInput = () => {
      quietAt = Date.now() + PREFETCH_QUIET_MS;
      arm();
    };

    const unlisten = onUserInput(onInput, IDLE_INTERRUPTS);
    document.addEventListener("visibilitychange", onInput);
    rearm.current = arm;
    arm();
    return () => {
      live = false;
      rearm.current = () => {};
      clearTimeout(timer);
      cancelIdle();
      unmounted.abort();
      unlisten();
      document.removeEventListener("visibilitychange", onInput);
    };
  }, [qc]);

  useEffect(() => { rearm.current(); }, [signature, selectedKey]);
}
