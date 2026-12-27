"use client";


import { useEffect, useRef } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";

import { unreadTargets } from "@/lib/chatUnread";
import type { FanId } from "@/lib/fanId";
import { BURST_IDLE, burstSettled, burstStep } from "@/lib/burstSettle";
import { onIdle, onUserInput, USER_INPUT_EVENTS } from "@/lib/idle";
import { warmClaimKey } from "@/lib/notifyWarm";
import type { OFChatItem, OFMessage } from "@/lib/relay";
import { prefetchChatMessages, warmThread } from "./useChatMessages";
import { seedQueryOptions } from "./useChatMessagesLocal";

export const UNREAD_PREFETCH_TIERS: readonly number[] = [3, 2, 2];
export const UNREAD_WARM_REUSE_MS = 20_000;
export const PREFETCH_QUIET_MS = 2_500;
export const PREFETCH_IDLE_TIMEOUT_MS = 2_000;
const TRIED_CAP = 500;
const FIRST_TIER_LEADING = 2;
export const IDLE_INTERRUPTS = [...USER_INPUT_EVENTS.filter((e) => e !== "pointermove"), "scroll"];

type Warm = { aid: string; fid: FanId; lastId: number | undefined; key: string };

const threadKey = ({ aid, fid }: Warm) => ["messages", aid, fid] as const;

function threadHolds(qc: QueryClient, w: Warm): boolean {
  const cached = qc.getQueryData<OFMessage[]>(threadKey(w));
  return !!cached?.length && (w.lastId == null || cached.some((m) => String(m.id) === String(w.lastId)));
}

// Claimed once ever, even if aborted: retrying an abort loops paid OF calls.
function claim(qc: QueryClient, tried: Set<string>, w: Warm): boolean {
  if (tried.has(w.key)) return false;
  tried.add(w.key);
  if (tried.size > TRIED_CAP) tried.delete(tried.values().next().value!);
  return !threadHolds(qc, w);
}

function observers(qc: QueryClient, w: Warm): number {
  return qc.getQueryCache().find({ queryKey: threadKey(w), exact: true })?.getObserversCount() ?? 0;
}

function threadBusy(qc: QueryClient, w: Warm): boolean {
  return observers(qc, w) > 0 || (qc.getQueryState(threadKey(w))?.fetchStatus ?? "idle") !== "idle";
}

export function useUnreadMessagesPrefetch(
  rows: OFChatItem[],
  ready: boolean,
  tiers: readonly number[] = UNREAD_PREFETCH_TIERS,
) {
  const qc = useQueryClient();
  const tried = useRef(new Set<string>());
  const chain = useRef<Promise<void>>(Promise.resolve());
  const rearm = useRef(() => {});

  const [first = 0, ...idle] = tiers;
  const total = idle.reduce((a, b) => a + b, first);
  const top: Warm[] = [];
  for (const { accountId: aid, fanId: fid, chat } of unreadTargets(rows)) {
    if (top.length >= total) break;
    const lastId = chat.lastMessage?.id;
    top.push({ aid, fid, lastId, key: warmClaimKey(aid, fid, lastId) });
  }
  const idleTiers: Warm[][] = [];
  let at = first;
  for (const n of idle) {
    idleTiers.push(top.slice(at, at + n));
    at += n;
  }
  const latest = useRef({ firstTier: top.slice(0, first), idleTiers, ready });
  latest.current = { firstTier: top.slice(0, first), idleTiers, ready };
  const signature = top.map((t) => t.key).join(",");
  const firstSignature = top.slice(0, first).map((t) => t.key).join(",");
  const hasIdleTiers = idle.length > 0;
  const burstRef = useRef(BURST_IDLE);

  useEffect(() => {
    if (!ready) return;
    const warmFirst = () => {
      const turn = chain.current;
      const reads: Promise<void>[] = [];
      for (const w of latest.current.firstTier) {
        if (!claim(qc, tried.current, w)) continue;
        void qc.prefetchQuery(seedQueryOptions(w.aid, w.fid, undefined, true));
        reads.push(turn.then(() => prefetchChatMessages(qc, w.aid, w.fid)));
      }
      if (reads.length) chain.current = Promise.all(reads).then(() => {});
    };
    const d = burstStep(burstRef.current, Date.now(), FIRST_TIER_LEADING);
    burstRef.current = d.next;
    if (d.kind === "flush") {
      warmFirst();
      return;
    }
    const timer = setTimeout(() => {
      burstRef.current = burstSettled(Date.now(), FIRST_TIER_LEADING);
      warmFirst();
    }, d.wait);
    return () => clearTimeout(timer);
  }, [ready, firstSignature, qc]);

  useEffect(() => {
    if (!hasIdleTiers) return;
    let live = true;
    let running = false;
    let inFlight: Warm | null = null;
    let pass = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cancelIdle = () => {};

    const untried = () => latest.current.ready
      ? latest.current.idleTiers.find((ws) => ws.some((w) => !tried.current.has(w.key)))
      : undefined;
    const disarm = () => {
      clearTimeout(timer);
      timer = undefined;
      cancelIdle();
      cancelIdle = () => {};
    };
    const arm = () => {
      disarm();
      if (!live || running || document.hidden || !untried()) return;
      timer = setTimeout(() => {
        timer = undefined;
        cancelIdle = onIdle(() => { cancelIdle = () => {}; void run(); }, PREFETCH_IDLE_TIMEOUT_MS);
      }, PREFETCH_QUIET_MS);
    };
    const interrupt = () => {
      pass.abort();
      arm();
    };

    const warm = async (w: Warm, signal: AbortSignal) => {
      if (signal.aborted || !latest.current.ready) return;
      if (!latest.current.idleTiers.some((ws) => ws.some((x) => x.key === w.key))) return;
      if (!claim(qc, tried.current, w) || threadBusy(qc, w)) return;
      inFlight = w;
      await warmThread(qc, w.aid, w.fid);
      inFlight = null;
    };

    const run = async () => {
      const tier = untried();
      if (!live || !tier) return;
      running = true;
      pass = new AbortController();
      const { signal } = pass;
      for (const w of tier) {
        const step = chain.current.then(() => warm(w, signal));
        chain.current = step;
        await step;
      }
      running = false;
      arm();
    };

    const unlisten = onUserInput(interrupt, IDLE_INTERRUPTS);
    document.addEventListener("visibilitychange", interrupt);
    rearm.current = arm;
    arm();

    return () => {
      live = false;
      rearm.current = () => {};
      disarm();
      pass.abort();
      if (inFlight && observers(qc, inFlight) === 0) void qc.cancelQueries({ queryKey: threadKey(inFlight), exact: true });
      unlisten();
      document.removeEventListener("visibilitychange", interrupt);
    };
  }, [hasIdleTiers, qc]);

  useEffect(() => { rearm.current(); }, [ready, signature]);
}
