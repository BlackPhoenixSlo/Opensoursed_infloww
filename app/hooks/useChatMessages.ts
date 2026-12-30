"use client";


import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { extendQueryResult } from "@/lib/extendQueryResult";

import { relay, type OFMessage, type OFMessagesResp } from "@/lib/relay";
import { isThreadHeadPath, THREAD_PAGE_SIZE, threadHeadInlineKey, threadHeadPath } from "@/lib/bootPaths";
import { claimInlined } from "@/lib/inlineBoot";
import { registerIdentityReset } from "@/lib/identityReset";
import { compareFanIds, isValidFanId, sameUserId, type FanId } from "@/lib/fanId";
import type { SendFailure } from "@/lib/sendFailure";
import { eventBus } from "@/lib/events";
import { absorbEcho, appendMsg, awaitingEcho, carryOptimisticMeta, dropMsg, dropTombstoned, failMsg, reconcileMsg, sameSend, THREAD_KEEP, toUtcIso, trimThread } from "@/lib/threadCache";
import { perfDelivered, perfError, perfLog, perfOpId, perfPaintPending } from "@/lib/perfLog";
import { chatUpKey } from "@/lib/perfUpstream";
import { watchWire, wireNow, wireTiming } from "@/lib/perfResource";
import { newestThumbs, preloadImages } from "@/lib/ofMedia";
import { asBackground, useYieldOnOpen } from "@/lib/yieldOnOpen";
import { savedRowsOnly, seedKey } from "./useChatMessagesLocal";

import {
  canLoadOlder, hasOlder as pagerHasOlder, initialOlderPager, isLoadingOlder as pagerLoading, OLDER_TIMEOUT_MS,
  olderFailed as pagerFailed, olderPagerReducer, type OlderPager, type OlderPagerAction,
} from "./olderPager";

const PAGE_SIZE = THREAD_PAGE_SIZE;
// Mirrors service/attribution.py _MASS_PLACEHOLDER_BASE: per-recipient optimistic rows from mass-send; OF never returns an id this high
export const MASS_PLACEHOLDER_MIN = 5_000_000_000_000_000;
// 6e15 starts ledger-synthesized TIP rows (transaction_ingest _TIP_MSG_ID_BASE): permanent, the WS pump never saw them, so staleness rules must never touch them
export const MASS_PLACEHOLDER_END = 6_000_000_000_000_000;
// A placeholder only bridges send to delivery (OF's queue can lag minutes): uncorroborated while a fetched message is this much newer, it is stale
const MASS_PLACEHOLDER_GRACE_MS = 10 * 60_000;
const MASS_PLACEHOLDER_MAX_AGE_MS = 60 * 60_000;
const STALE_MS = 15_000;
const POLL_MS_OFFLINE = 30_000;
const POLL_MS_REALTIME = 2 * 60_000;

export interface UseChatMessagesOpts {
  accountId: string | null;
  fanId: FanId | null;
  enabled?: boolean;
  prefetchWindowMs?: number;
  // Head reads ask the relay to peek: OF leaves the chat unread
  peek?: boolean;
}

export function messagesPaintKey(accountId: string, fanId: FanId | null): string {
  return `chat.messages:${accountId}:${fanId ?? ""}`;
}

function oldestFetchedId(page: OFMessage[]): FanId | null {
  return page.find((m) => isValidFanId(m.id))?.id ?? null;
}

type ThreadHead = { oldest: FanId | null; hasMore?: boolean; continuation?: string; at: number };
export const THREAD_HEADS_MAX = 200;
const heads = new Map<string, ThreadHead>();

export function threadHeadCount(): number {
  return heads.size;
}

function rememberHead(key: string, entry: ThreadHead): void {
  heads.delete(key);
  heads.set(key, entry);
  while (heads.size > THREAD_HEADS_MAX) {
    const old = heads.keys().next().value;
    if (old === undefined) break;
    heads.delete(old);
  }
}

registerIdentityReset(() => heads.clear());

export function liveHeadFetched(accountId: string, fanId: FanId): boolean {
  return heads.has(`${accountId}:${fanId}`);
}

export function forgetThreadHead(accountId: string, fanId: FanId): void {
  heads.delete(`${accountId}:${fanId}`);
}

function headCursor(head: ThreadHead | undefined, data: OFMessage[] | undefined): FanId | null {
  if (!head || !data) return null;
  return head.continuation ?? (data.some((m) => sameUserId(m.id, head.oldest)) ? head.oldest : null);
}

function saysNoOlder(head: ThreadHead | undefined, data: OFMessage[] | undefined): boolean {
  return head?.hasMore === false && !!data?.some((m) => sameUserId(m.id, head.oldest));
}

export function isHeadMessagesUrl(fanId: FanId, peek: boolean): (name: string) => boolean {
  const path = `/api/of/v2/chats/${fanId}/messages`;
  return (name) => {
    try {
      const u = new URL(name, "http://x");
      return u.pathname === path && isThreadHeadPath(name)
        && (peek ? u.searchParams.get("peek") === "1" : !u.searchParams.has("peek"));
    } catch {
      return false;
    }
  };
}

async function fetchHeadPage(
  accountId: string,
  fanId: FanId,
  { priority, signal, peek = false, opId }: { priority?: "background"; signal?: AbortSignal; peek?: boolean; opId?: string } = {},
): Promise<{ list: OFMessage[]; hasMore: boolean; cursor: FanId | null }> {
  const resp = await relay.get<OFMessagesResp>(
    threadHeadPath(fanId, peek),
    { accountId, priority, up: [chatUpKey(accountId, fanId), ...(opId ? [opId] : [])] },
    signal,
  );
  const list = (resp.list || []).slice().reverse();
  const oldest = oldestFetchedId(list);
  const key = `${accountId}:${fanId}`;
  rememberHead(key, { oldest: oldest ?? heads.get(key)?.oldest ?? null, hasMore: !!resp.hasMore, continuation: resp.nextBeforeId, at: Date.now() });
  return { list, hasMore: !!resp.hasMore, cursor: resp.nextBeforeId ?? oldest };
}

export function prefetchChatMessages(
  qc: QueryClient,
  accountId: string,
  fanId: FanId,
  { staleTime = STALE_MS, yieldOnOpen = true, user = false }: { staleTime?: number; yieldOnOpen?: boolean; user?: boolean } = {},
): Promise<void> {
  const queryKey = ["messages", accountId, fanId] as const;
  return qc.prefetchQuery({
    queryKey,
    queryFn: ({ signal }) => {
      const read = async () => {
        const { list } = await fetchHeadPage(accountId, fanId, {
          priority: user ? undefined : "background", signal, peek: true,
        });
        return dropTombstoned(accountId, mergeTopPage(qc.getQueryData<OFMessage[]>(queryKey) || [], dropTombstoned(accountId, list)));
      };
      return yieldOnOpen ? asBackground(queryKey, read) : read();
    },
    staleTime,
  });
}

export async function warmThread(qc: QueryClient, accountId: string, fanId: FanId): Promise<void> {
  await prefetchChatMessages(qc, accountId, fanId);
  const thread = qc.getQueryCache().find<OFMessage[]>({ queryKey: ["messages", accountId, fanId], exact: true });
  if (thread && thread.getObserversCount() === 0) preloadImages(newestThumbs(thread.state.data ?? [], accountId, 6));
}

export const SSE_DROP_GRACE_MS = 6_000;

export function useChatMessages({
  accountId, fanId, enabled = true, prefetchWindowMs, peek = false,
}: UseChatMessagesOpts) {
  const qc = useQueryClient();
  const ridesPrefetch = prefetchWindowMs !== undefined;

  const [sseConnected, setSseConnected] = useState(() => eventBus.isConnected(accountId ?? undefined));
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let initial = true;
    const off = eventBus.onStateChange((up) => {
      const first = initial;
      initial = false;
      clearTimeout(timer);
      if (up || first) setSseConnected(up);
      else timer = setTimeout(() => setSseConnected(false), SSE_DROP_GRACE_MS);
    }, accountId ?? undefined);
    return () => { clearTimeout(timer); off(); };
  }, [accountId]);

  // Load-older cursor prefers the lowest id FETCHED this mount over the cache minimum: a cached block below a gap would skip the unfetched middle for good
  const oldestCursorRef = useRef<FanId | null>(null);
  const lowerCursor = useCallback((n: FanId | null) => {
    if (n == null) return;
    const cur = oldestCursorRef.current;
    oldestCursorRef.current = cur == null || compareFanIds(n, cur) < 0 ? n : cur;
  }, []);
  const queryKey = ["messages", accountId, fanId] as const;
  const selectThread = useCallback(
    (list: OFMessage[]) => dropTombstoned(accountId, selectMessages(list)), [accountId],
  );

  const chatKey = `${accountId ?? ""}:${fanId ?? ""}`;
  const chatRef = useRef(chatKey);
  const [openedAt, setOpenedAt] = useState(Date.now);
  const switched = chatRef.current !== chatKey;
  const opened = switched ? Date.now() : openedAt;
  const freshSince = opened - (prefetchWindowMs ?? STALE_MS);
  const lastHead = ridesPrefetch ? heads.get(chatKey) : undefined;
  const prefetchHead = lastHead && lastHead.at >= freshSince ? lastHead : undefined;
  const startPager = (): OlderPager => initialOlderPager(saysNoOlder(prefetchHead, qc.getQueryData<OFMessage[]>(queryKey)));
  const [pager, setPager] = useState<OlderPager>(startPager);
  const pagerRef = useRef(pager);
  const dispatchPager = useCallback((action: OlderPagerAction) => {
    pagerRef.current = olderPagerReducer(pagerRef.current, action);
    setPager((s) => olderPagerReducer(s, action));
  }, []);
  useLayoutEffect(() => { pagerRef.current = pager; }, [pager]);
  const olderSeqRef = useRef(0);
  const olderAbortRef = useRef<AbortController | null>(null);

  if (switched) {
    chatRef.current = chatKey;
    setOpenedAt(opened);
    oldestCursorRef.current = null;
    setPager(startPager());
  }
  useEffect(() => () => {
    olderAbortRef.current?.abort();
    if (accountId && fanId != null) trimLeftThread(qc, accountId, fanId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatKey, qc]);

  const query = useQuery<OFMessage[]>({
    queryKey,
    enabled: enabled && !!accountId && fanId != null,
    queryFn: async ({ signal }) => {
      if (!accountId || fanId == null) return [];
      const opId = perfOpId("chat.messages");
      const seeded = new Set(qc.getQueriesData<{ messages?: { message_id: number | string }[] }>({ queryKey: seedKey(accountId, fanId) })
        .flatMap(([, d]) => d?.messages ?? []).map((r) => String(r.message_id)));
      const cold = savedRowsOnly(qc.getQueryData<OFMessage[]>(queryKey) || [], seeded);
      const phase = cold ? "initial" : "refresh";
      perfLog(opId, "chat.messages", "requested", {
        accountId, fanId, phase, limit: PAGE_SIZE,
      });
      if (cold) perfPaintPending(messagesPaintKey(accountId, fanId), opId);
      watchWire();
      const sentAt = wireNow();
      try {
        const { list, hasMore: more, cursor } = await fetchHeadPage(accountId, fanId, { signal, peek, opId });
        if (chatRef.current === `${accountId}:${fanId}`) {
          lowerCursor(cursor);
          dispatchPager({ type: "head", hasMore: more, settled: oldestCursorRef.current != null || !more });
        }
        perfDelivered(opId, "chat.messages", {
          count: list.length, hasMore: more, phase, ...wireTiming(isHeadMessagesUrl(fanId, peek), sentAt),
        });
        // Refetch overwrites the cache: merge the fresh page so load-older pages and optimistic rows survive
        const prev = qc.getQueryData<OFMessage[]>(queryKey) || [];
        return dropTombstoned(accountId, mergeTopPage(prev, dropTombstoned(accountId, list)));
      } catch (err) {
        perfError(opId, "chat.messages", {
          message: (err as Error)?.message, aborted: signal?.aborted, phase,
        });
        throw err;
      }
    },
    select: selectThread,
    staleTime: prefetchWindowMs ?? STALE_MS,
    // eslint-disable-next-line local/no-fixed-polling -- already SSE-aware: live/offline rate picked from sseConnected
    refetchInterval: enabled ? (sseConnected ? POLL_MS_REALTIME : POLL_MS_OFFLINE) : false,
    // Two windows can show one chat; background-tab throttling slows the popout's poll, so refetch on focus
    refetchOnWindowFocus: true,
  });

  useYieldOnOpen(qc, queryKey, enabled && !!accountId && fanId != null, query.refetch);

  useEffect(() => {
    if (!sseConnected || !enabled || !accountId || fanId == null) return;
    if (query.isFetching) return;
    // The server read this head before the page had an event stream: a message sent in between is in neither
    if (!claimInlined(threadHeadInlineKey(accountId, fanId))) return;
    void prefetchChatMessages(qc, accountId, fanId, { yieldOnOpen: false, user: true, staleTime: 0 });
  }, [qc, accountId, fanId, enabled, sseConnected, query.isFetching]);

  const olderCursor = useCallback((): FanId | null => {
    const current = qc.getQueryData<OFMessage[]>(queryKey);
    if (oldestCursorRef.current != null) return oldestCursorRef.current;
    const head = ridesPrefetch ? heads.get(chatKey) : undefined;
    const newHeadComing = !!head && head.at < freshSince && qc.getQueryState(queryKey)?.fetchStatus === "fetching";
    if (newHeadComing) return null;
    const cursor = headCursor(head, current);
    if (cursor != null) return cursor;
    const oldest = current?.find((m) =>
      isValidFanId(m.id) && !(typeof m.id === "number" && m.id >= MASS_PLACEHOLDER_MIN))?.id;
    return oldest ?? null;
  }, [qc, queryKey, chatKey, ridesPrefetch, freshSince]);

  const loadOlder = useCallback(async (): Promise<{ added: number; hasMore: boolean }> => {
    if (!accountId || fanId == null) return { added: 0, hasMore: false };
    if (!canLoadOlder(pagerRef.current)) return { added: 0, hasMore: pagerHasOlder(pagerRef.current) };
    const oldest = olderCursor();
    if (oldest == null) return { added: 0, hasMore: false };

    const seq = ++olderSeqRef.current;
    dispatchPager({ type: "start", seq });
    const ctrl = new AbortController();
    olderAbortRef.current = ctrl;
    const timer = setTimeout(
      () => ctrl.abort(new DOMException("older page timed out", "TimeoutError")), OLDER_TIMEOUT_MS,
    );
    const startedFor = chatRef.current;
    const opId = perfOpId("chat.messages");
    perfLog(opId, "chat.messages", "requested", {
      accountId, fanId, phase: "older", before_id: oldest, limit: PAGE_SIZE,
    });
    try {
      const resp = await relay.get<OFMessagesResp>(
        `/api/of/v2/chats/${fanId}/messages?limit=${PAGE_SIZE}&order=desc&before_id=${oldest}`,
        { accountId, up: [opId] },
        ctrl.signal,
      );
      const older = (resp.list || []).slice().reverse();
      if (chatRef.current !== startedFor) return { added: 0, hasMore: false };
      const more = !!resp.hasMore;
      const low = resp.nextBeforeId ?? oldestFetchedId(older);
      const progressed = low != null && compareFanIds(low, oldest) < 0;
      lowerCursor(low);
      dispatchPager({ type: "page", seq, hasMore: more, progressed });
      perfDelivered(opId, "chat.messages", {
        count: older.length, hasMore: more, progressed, phase: "older",
      });
      if (older.length === 0) return { added: 0, hasMore: more && progressed };

      qc.setQueryData<OFMessage[]>(queryKey, (prev = []) =>
        dropTombstoned(accountId, mergeOlderPage(prev, older)),
      );
      return { added: older.length, hasMore: more && progressed };
    } catch (err) {
      const timedOut = (ctrl.signal.reason as Error | undefined)?.name === "TimeoutError";
      dispatchPager({ type: "fail", seq });
      perfError(opId, "chat.messages", { message: (err as Error)?.message, phase: "older", timedOut });
      if (ctrl.signal.aborted && !timedOut) return { added: 0, hasMore: false };
      throw err;
    } finally {
      clearTimeout(timer);
      if (olderAbortRef.current === ctrl) olderAbortRef.current = null;
    }
  }, [accountId, fanId, qc, queryKey, lowerCursor, olderCursor, dispatchPager]);

  const refresh = useCallback(async () => {
    await qc.invalidateQueries({ queryKey });
  }, [qc, queryKey]);

  const appendLocal = useCallback(
    (msg: OFMessage) => { qc.setQueryData<OFMessage[]>(queryKey, (prev = []) => appendMsg(prev, msg)); },
    [qc, queryKey],
  );

  const reconcileLocal = useCallback(
    (tempId: number, serverMsg: OFMessage) => {
      qc.setQueryData<OFMessage[]>(queryKey, (prev = []) => reconcileMsg(prev, tempId, serverMsg));
    },
    [qc, queryKey],
  );

  const failLocal = useCallback(
    (tempId: number, failure?: SendFailure) => {
      qc.setQueryData<OFMessage[]>(queryKey, (prev = []) => failMsg(prev, tempId, failure));
    },
    [qc, queryKey],
  );

  const dropLocal = useCallback(
    (tempId: number) => { qc.setQueryData<OFMessage[]>(queryKey, (prev = []) => dropMsg(prev, tempId)); },
    [qc, queryKey],
  );

  if (saysNoOlder(prefetchHead, query.data)) {
    const exhaust = { type: "head", hasMore: false, settled: true } as const;
    if (olderPagerReducer(pager, exhaust) !== pager) setPager((s) => olderPagerReducer(s, exhaust));
  }
  return extendQueryResult(query, {
    loadOlder,
    olderCursor,
    hasOlder: pagerHasOlder(pager),
    isLoadingOlder: pagerLoading(pager),
    olderFailed: pagerFailed(pager),
    headSettled: pager.headSettled || prefetchHead?.hasMore === false || headCursor(prefetchHead, query.data) != null,
    liveHead: (heads.get(chatKey)?.at ?? -Infinity) >= freshSince,
    refresh,
    appendLocal,
    reconcileLocal,
    failLocal,
    dropLocal,
  });
}

function trimLeftThread(qc: QueryClient, accountId: string, fanId: FanId): void {
  setTimeout(() => {
    const q = qc.getQueryCache().find<OFMessage[]>({ queryKey: ["messages", accountId, fanId], exact: true });
    const list = q?.state.data;
    if (!q || !list || q.getObserversCount() > 0) return;
    const next = trimThread(list, THREAD_KEEP);
    if (next === list) return;
    qc.setQueryData(q.queryKey, next, { updatedAt: q.state.dataUpdatedAt });
    const key = `${accountId}:${fanId}`;
    const head = heads.get(key);
    if (head) {
      head.hasMore = undefined;
      head.continuation = undefined;
    }
  }, 0);
}

function isWideExactMessageId(id: FanId): boolean {
  return typeof id === "string" && isValidFanId(id) && compareFanIds(id, Number.MAX_SAFE_INTEGER) > 0;
}

function numericMessageId(id: FanId): number {
  if (typeof id === "string" && (!isValidFanId(id) || isWideExactMessageId(id))) {
    return NaN;
  }
  const numeric = Number(id);
  return Number.isSafeInteger(numeric) ? numeric : NaN;
}

export function selectMessages(list: OFMessage[], now: number = Date.now()): OFMessage[] {
  const seen = new Set<string>();
  let changed = false;
  const out: OFMessage[] = [];
  for (const m of list) {
    const k = String(m.id);
    if (seen.has(k)) { changed = true; continue; }
    seen.add(k);
    const id = numericMessageId(m.id);
    if (id >= MASS_PLACEHOLDER_MIN && id < MASS_PLACEHOLDER_END) {
      const at = Date.parse(toUtcIso(m.createdAt));
      if (Number.isFinite(at) && now - at > MASS_PLACEHOLDER_MAX_AGE_MS) {
        changed = true;
        continue;
      }
    }
    out.push(m);
  }
  return changed ? out : list;
}

export function orderThread(rows: OFMessage[]): OFMessage[] {
  const timed: OFMessage[] = [];
  const tail: OFMessage[] = [];
  for (const m of rows) {
    const id = numericMessageId(m.id);
    // Tip rows carry a synthetic id (6e15 + tx.id) that says nothing about time: sort by created_at, not id
    const timePositioned =
      (Number.isFinite(id) && id > 0 && id < MASS_PLACEHOLDER_MIN) ||
      id >= MASS_PLACEHOLDER_END ||
      isWideExactMessageId(m.id);
    (timePositioned ? timed : tail).push(m);
  }
  timed.sort((a, b) => {
    const ta = Date.parse(toUtcIso(a.createdAt));
    const tb = Date.parse(toUtcIso(b.createdAt));
    const da = Number.isFinite(ta) ? ta : 0;
    const db = Number.isFinite(tb) ? tb : 0;
    return da !== db ? da - db : compareFanIds(a.id, b.id);
  });
  const out = [...timed, ...tail];
  let moved = out.length !== rows.length;
  for (let i = 0; !moved && i < out.length; i++) {
    if (out[i] !== rows[i]) moved = true;
  }
  return moved ? out : rows;
}

export function mergeTopPage(
  prev: OFMessage[],
  fresh: OFMessage[],
  now: number = Date.now(),
): OFMessage[] {
  if (prev.length === 0) return fresh;
  const prevById = new Map(prev.map((m) => [String(m.id), m]));
  const pending = prev.filter(awaitingEcho);
  const absorbed = new Set<number>();
  const matchesPoll = (p: OFMessage, m: OFMessage) =>
    p.fromUser?.id != null && m.fromUser?.id != null && sameUserId(p.fromUser.id, m.fromUser.id) && sameSend(p, m)
    && Date.parse(toUtcIso(m.createdAt)) >= Date.parse(toUtcIso(p.createdAt)) - 60_000;
  const freshMerged = fresh.map((m, idx) => {
    const had = prevById.get(String(m.id));
    if (had?._tempId != null) return carryOptimisticMeta(had, m);
    if (!had && pending.length > 0 && m.fromUser?.id != null) {
      const cands = pending.filter((p) => !absorbed.has(p._tempId!) && matchesPoll(p, m));
      if (cands.length > 0) {
        const hasUncertain = cands.some((p) => p._failedUncertain);
        const unseenMatches = hasUncertain
          ? fresh.slice(idx).filter((u) => !prevById.has(String(u.id)) && cands.some((p) => matchesPoll(p, u))).length
          : cands.length;
        if (!hasUncertain || cands.length <= unseenMatches) {
          const hit = cands.find((p) => !p._failed) ?? cands[0];
          absorbed.add(hit._tempId!);
          return absorbEcho(hit, m);
        }
      }
    }
    return m;
  });
  const freshIds = new Set(freshMerged.map((m) => String(m.id)));
  let minFreshId = Infinity;
  let maxFreshId = -Infinity;
  let maxFreshAt = 0;
  for (const m of freshMerged) {
    const id = numericMessageId(m.id);
    if (!Number.isFinite(id) || id <= 0 || id >= MASS_PLACEHOLDER_MIN) continue;
    if (id < minFreshId) minFreshId = id;
    if (id > maxFreshId) maxFreshId = id;
    const at = Date.parse(toUtcIso(m.createdAt));
    if (Number.isFinite(at) && at > maxFreshAt) maxFreshAt = at;
  }
  const older: OFMessage[] = [];
  const tail: OFMessage[] = [];
  for (const m of prev) {
    if (m._head || freshIds.has(String(m.id)) || (m._tempId != null && absorbed.has(m._tempId))) continue;
    const id = numericMessageId(m.id);
    if (id >= MASS_PLACEHOLDER_MIN && id < MASS_PLACEHOLDER_END) {
      const at = Date.parse(toUtcIso(m.createdAt));
      const stale = Number.isFinite(at) && (
        maxFreshAt > at + MASS_PLACEHOLDER_GRACE_MS
        || now - at > MASS_PLACEHOLDER_MAX_AGE_MS
      );
      if (stale) continue;
      tail.push(m);
      continue;
    }
    if (id > 0 && id < minFreshId) { older.push(m); continue; }
    // OF serves a contiguous newest slice: an id inside its span that it omitted was deleted/unsent upstream
    if (id > 0 && id <= maxFreshId) continue;
    tail.push(m);
  }
  if (older.length === 0 && tail.length === 0) return orderThread(freshMerged);
  return orderThread([...older, ...freshMerged, ...tail]);
}

export function mergeOlderPage(prev: OFMessage[], older: OFMessage[]): OFMessage[] {
  if (older.length === 0) return prev;
  const fresh = new Map(older.map((m) => [String(m.id), m]));
  let minFetchedId = Infinity;
  let maxFetchedId = -Infinity;
  for (const m of older) {
    const id = numericMessageId(m.id);
    // Synthetic bands never bound an OF id range: they would stretch max and make every cached row above look deleted
    if (!Number.isFinite(id) || id <= 0 || id >= MASS_PLACEHOLDER_MIN) continue;
    if (id < minFetchedId) minFetchedId = id;
    if (id > maxFetchedId) maxFetchedId = id;
  }
  const upgraded: OFMessage[] = [];
  for (const m of prev) {
    const hit = fresh.get(String(m.id));
    if (hit) { upgraded.push(hit); continue; }
    const id = numericMessageId(m.id);
    if (id > 0 && id < MASS_PLACEHOLDER_MIN
        && id >= minFetchedId && id <= maxFetchedId) continue;
    upgraded.push(m);
  }
  const have = new Set(prev.map((m) => String(m.id)));
  const added = older.filter((m) => !have.has(String(m.id)));
  return orderThread([...upgraded, ...added]);
}
