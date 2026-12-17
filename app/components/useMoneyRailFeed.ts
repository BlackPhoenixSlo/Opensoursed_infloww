"use client";


import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { focusManager, useQueries, useQueryClient } from "@tanstack/react-query";

import { canAccount } from "@/lib/platform";
import { relay, type AccountMeta, type OFChatItem } from "@/lib/relay";
import { compareFanIds, type FanId, sameUserId } from "@/lib/fanId";
import { stripHtmlPreview } from "@/lib/htmlPreview";
import type { AttributionEntry, AttributionResponse } from "@/hooks/useChatAttribution";
import { useDeferredMount } from "@/hooks/useDeferredMount";
import { useOfReadGate } from "@/hooks/useOfReadGate";
import { gateOptions } from "@/lib/ofReadGate";
import { scheduleDeferredNotify } from "@/lib/frameNotify";
import {
  mapOfTypeToKey,
  historyIds,
  readNotifHistory,
  type CachedNotification,
  type NotifTypeKey,
} from "@/lib/notifSettings";
import { MONEY_ROWS_CAP, MONEY_TYPES, isMoney, type MoneyTypeKey } from "@/lib/notifText";
import { readMoneyList } from "@/lib/moneyLists";
import {
  SEEN_KEY,
  readSeenTs,
  resolveRailAccounts,
  unseenCountOf,
  writeSeenTs,
  type NotificationItem,
  type RailSettings,
} from "@/lib/moneyRailStorage";

const DETAIL_ROWS_LOOKAHEAD = 3;
const DETAIL_ROWS_MAX = 12;
const DETAIL_REFRESH_MIN_GAP_MS = 10_000;
const CACHED_ROW_FRESH_MS = 60_000;
export const SEEN_WRITE_THROTTLE_MS = 15_000;
export const DETAIL_BURST_SETTLE_MS = 250;
export const DETAIL_BURST_MAX_WAIT_MS = 1_000;
const LIST_STALE_MS = 5 * 60_000;
const LIST_SAFETY_POLL_MS = 10 * 60_000;
const LIST_ROOTS = ["notif-list"] as const;

export interface MergedItem {
  n: NotificationItem;
  accountId: string;
  typeKey: NotifTypeKey;
  ts: number;
}

export interface ReplyState {
  text: string;
  outbound: boolean;
  seen: boolean;
  unread: boolean;
  byBot: boolean;
  stale: boolean;
  sendState: "pending" | "failed" | "uncertain" | null;
}

export function lastOutboundOf(
  resp: AttributionResponse | undefined,
): { messageId: FanId; automationKind: string | null } | null {
  const entries = Object.entries(resp?.by_msg_id ?? {});
  if (entries.length === 0) return null;
  let best: { messageId: FanId; automationKind: string | null } | null = null;
  for (const [id, entry] of entries) {
    // Keep the id as exact text: Number(id) rounds Fansly snowflakes and broke the string === against the wire id (byBot never fired).
    if (!/^\d+$/.test(id)) continue;
    if (!best || compareFanIds(id, best.messageId) > 0) {
      best = { messageId: id, automationKind: (entry as AttributionEntry).automation_kind ?? null };
    }
  }
  return best;
}

function msgTs(m?: { createdAt?: string } | null): number {
  return m?.createdAt ? Date.parse(m.createdAt) || 0 : 0;
}

export function replyStateOf(
  detail: OFChatItem | null,
  cached: OFChatItem | null,
  accountId: string,
  lastOutbound: { messageId: FanId; automationKind: string | null } | null = null,
): ReplyState | null {
  const dLm = detail?.lastMessage ?? null;
  const cLm = cached?.lastMessage ?? null;
  const cacheIsNewer = !!cLm && msgTs(cLm) > msgTs(dLm);
  const lm = cacheIsNewer ? cLm : (dLm ?? cLm);
  if (!lm) return null;

  // Receipt ids compare via compareFanIds, not Math.max: float64 mangles Fansly snowflakes.
  const lastReadCandidates = [detail?.lastReadMessageId, cached?.lastReadMessageId]
    .filter((v): v is NonNullable<typeof v> => v != null && String(v) !== "0");
  const lastRead: FanId | null = lastReadCandidates.length
    ? lastReadCandidates.reduce((a, b) => (compareFanIds(a, b) >= 0 ? a : b))
    : null;
  // String-normalized: a Fansly fromUser.id is a string snowflake, Number() never matched it.
  const outbound = sameUserId(lm.fromUser?.id, accountId);
  const text = lm.text?.trim()
    ? stripHtmlPreview(lm.text, 60)
    : lm.mediaCount
      ? `(${lm.mediaCount} media)`
      : "";
  const stale = cacheIsNewer && !!dLm;

  // Claim a bot sent it only when the attribution row is FOR this exact message; else stay silent (no false orange dot).
  const byBot =
    outbound &&
    !stale &&
    lm.id != null &&
    lastOutbound != null &&
    sameUserId(lastOutbound.messageId, lm.id) &&
    !!lastOutbound.automationKind;

  return {
    text,
    outbound,
    seen: outbound && !stale && !lm._sendState && lastRead != null && lm.id != null && compareFanIds(lastRead, lm.id) >= 0,
    unread: !outbound && ((cached?.unreadMessagesCount ?? detail?.unreadMessagesCount ?? 0) > 0
      || !!(cached?.hasUnread ?? detail?.hasUnread)),
    byBot,
    stale,
    sendState: outbound ? lm._sendState ?? null : null,
  };
}

export function payerIdOf(m: MergedItem): FanId | undefined {
  return m.n.user?.id ?? m.n.fromUser?.id;
}

export function distinctPayers(
  rows: readonly MergedItem[], cap = Infinity,
): { accountId: string; fanId: FanId }[] {
  const out: { accountId: string; fanId: FanId }[] = [];
  const seen = new Set<string>();
  for (const m of rows) {
    const fanId = payerIdOf(m);
    if (!fanId) continue;
    const key = `${m.accountId}:${fanId}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ accountId: m.accountId, fanId });
    if (out.length >= cap) break;
  }
  return out;
}

export function mergeMoneyRows(
  lists: readonly { aid: string; type: MoneyTypeKey; rows: readonly NotificationItem[] | undefined }[],
  history: Readonly<Record<string, readonly CachedNotification[]>>,
  accountIds: readonly string[],
): MergedItem[] {
  const acc: MergedItem[] = [];
  const seenIds = new Set<string>();
  for (const { aid, type, rows } of lists) {
    for (const n of rows ?? []) {
      const ts = n.createdAt ? Date.parse(n.createdAt) || 0 : 0;
      if (n.id != null) seenIds.add(`${aid}:${n.id}`);
      acc.push({ n, accountId: aid, typeKey: type, ts });
    }
  }
  for (const aid of accountIds) {
    for (const c of history[aid] ?? []) {
      const key = c.typeKey ?? mapOfTypeToKey(c.type);
      if (!isMoney(key)) continue;
      if (historyIds(c).some((id) => seenIds.has(`${aid}:${id}`))) continue;
      const ts = c.createdAt ? Date.parse(c.createdAt) || 0 : 0;
      acc.push({
        n: {
          id: c.id,
          type: c.type,
          text: c.text,
          createdAt: c.createdAt,
          user: c.user,
          replacePairs: c.replacePairs,
        },
        accountId: aid,
        typeKey: key,
        ts,
      });
    }
  }
  acc.sort((a, b) => b.ts - a.ts);
  return acc.slice(0, MONEY_ROWS_CAP);
}

function useTabVisible(): boolean {
  const [visible, setVisible] = useState(() => focusManager.isFocused());
  useEffect(() => focusManager.subscribe(setVisible), []);
  return visible;
}

interface StoredFeed {
  seenTs: number;
  hydrated: boolean;
}

type RailCandidate = Pick<AccountMeta, "id" | "platform" | "live_check"> & { session_dead_at?: string | null };

export const railCandidates = <T extends RailCandidate>(accounts: readonly T[]): T[] =>
  accounts.filter((a) => !a.session_dead_at && canAccount(a, "notifications"));

function useStableRefs<T>(values: readonly T[]): readonly T[] {
  const ref = useRef<readonly T[]>(values);
  if (ref.current.length !== values.length || values.some((v, i) => v !== ref.current[i])) {
    ref.current = values;
  }
  return ref.current;
}

function useSyncTick(): [number, () => void] {
  const verRef = useRef(0);
  const listenersRef = useRef<Set<() => void> | null>(null);
  if (!listenersRef.current) listenersRef.current = new Set();
  const subscribe = useCallback((cb: () => void) => {
    const set = listenersRef.current!;
    set.add(cb);
    return () => { set.delete(cb); };
  }, []);
  const get = useCallback(() => verRef.current, []);
  const bump = useCallback(() => {
    verRef.current += 1;
    for (const cb of listenersRef.current!) cb();
  }, []);
  return [useSyncExternalStore(subscribe, get, get), bump];
}

function sameNotif(a: NotificationItem, b: NotificationItem): boolean {
  return a === b || (
    a.id === b.id && a.type === b.type && a.text === b.text && a.createdAt === b.createdAt
    && a.user?.id === b.user?.id && a.user?.name === b.user?.name && a.user?.avatar === b.user?.avatar
    && a.replacePairs === b.replacePairs
  );
}

function sameReplyState(a: ReplyState, b: ReplyState): boolean {
  return a.text === b.text && a.outbound === b.outbound && a.seen === b.seen && a.unread === b.unread
    && a.byBot === b.byBot && a.stale === b.stale && a.sendState === b.sendState;
}

export function useMoneyRailFeed({
  settings,
  activeAccounts,
  open,
}: {
  settings: RailSettings;
  activeAccounts: readonly RailCandidate[];
  open: boolean;
}) {
  const [stored, setStored] = useState<StoredFeed>({ seenTs: 0, hydrated: false });
  // No useScope() on purpose: the rail watches every active model so money on another model is never missed.
  const { seenTs, hydrated } = stored;
  const liveSeenRef = useRef(0);
  const persistedSeenRef = useRef(0);
  const pendingSeenRef = useRef(0);
  const lastSeenWriteAtRef = useRef(0);
  const seenTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const flushSeen = useCallback(() => {
    if (seenTimerRef.current) {
      clearTimeout(seenTimerRef.current);
      seenTimerRef.current = null;
    }
    const ts = pendingSeenRef.current;
    if (ts <= 0) return;
    pendingSeenRef.current = 0;
    if (ts > readSeenTs()) {
      writeSeenTs(ts);
      lastSeenWriteAtRef.current = Date.now();
    }
  }, []);
  useEffect(() => {
    let seen = readSeenTs();
    if (!seen) {
      seen = Date.now();
      writeSeenTs(seen);
      lastSeenWriteAtRef.current = seen;
    }
    persistedSeenRef.current = seen;
    liveSeenRef.current = Math.max(liveSeenRef.current, seen);
    setStored({ seenTs: seen, hydrated: true });
  }, []);
  useEffect(() => {
    window.addEventListener("pagehide", flushSeen);
    return () => {
      window.removeEventListener("pagehide", flushSeen);
      flushSeen();
    };
  }, [flushSeen]);
  
  const targetAccountIds = useMemo<string[]>(
    () => resolveRailAccounts(settings, railCandidates(activeAccounts)),
    [settings, activeAccounts],
  );
  const gateOf = useOfReadGate(targetAccountIds, LIST_ROOTS);

  const visible = useTabVisible();
  const missedWhileHiddenRef = useRef(false);
  const [historyTick, bumpHistory] = useSyncTick();
  useEffect(() => {
    const bump = (ev: Event) => {
      const detail = (ev as CustomEvent<{ money?: boolean }>).detail;
      if (detail && detail.money === false) return;
      if (focusManager.isFocused()) bumpHistory();
      else missedWhileHiddenRef.current = true;
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === SEEN_KEY) {
        const ts = readSeenTs();
        persistedSeenRef.current = Math.max(persistedSeenRef.current, ts);
        liveSeenRef.current = Math.max(liveSeenRef.current, ts);
        setStored((s) => (s.seenTs === ts ? s : { ...s, seenTs: ts }));
      }
    };
    window.addEventListener("chatterly:notif-history", bump);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("chatterly:notif-history", bump);
      window.removeEventListener("storage", onStorage);
    };
  }, [bumpHistory]);

  // Not gated on open (a collapsed rail still renders live rows); keys match the bell's so both share one cache entry.
  const feedReady = useDeferredMount(500, 2_500);
  const queryDefs = useMemo(
    () => targetAccountIds.flatMap((aid) => MONEY_TYPES.map((type) => ({ aid, type }))),
    [targetAccountIds],
  );
  const listQueries = useQueries({
    queries: queryDefs.map(({ aid, type }) => ({
      queryKey: ["notif-list", aid, type] as const,
      queryFn: ({ signal }) => readMoneyList(aid, type, signal),
      enabled: hydrated && feedReady,
      staleTime: LIST_STALE_MS,
      refetchOnWindowFocus: false,
      // eslint-disable-next-line local/no-fixed-polling -- safety re-read of OF's feed for rows SSE missed
      refetchInterval: LIST_SAFETY_POLL_MS,
      ...gateOptions(gateOf(aid)),
    })),
  });

  const listDatas = useStableRefs(listQueries.map((q) => q.data));

  const anyRefreshing = listQueries.some((q) => q.isFetching);

  const prevMergedRef = useRef<MergedItem[]>([]);
  const merged = useMemo<MergedItem[]>(() => {
    const raw = mergeMoneyRows(
      queryDefs.map(({ aid, type }, i) => ({ aid, type, rows: listDatas[i] })),
      readNotifHistory(),
      targetAccountIds,
    );
    const prev = prevMergedRef.current;
    const byKey = new Map<string, MergedItem>();
    for (const item of prev) if (item.n.id != null) byKey.set(`${item.accountId}:${item.n.id}`, item);
    const next = raw.map((item) => {
      const hit = item.n.id != null ? byKey.get(`${item.accountId}:${item.n.id}`) : undefined;
      return hit && sameNotif(hit.n, item.n) && hit.typeKey === item.typeKey && hit.ts === item.ts ? hit : item;
    });
    if (next.length === prev.length && next.every((item, i) => item === prev[i])) return prev;
    prevMergedRef.current = next;
    return next;
  }, [listDatas, queryDefs, targetAccountIds, historyTick]);

  const showingRows = hydrated && visible && (open ? settings.bigRows : settings.smallRows) > 0;
  const newestTs = merged[0]?.ts ?? 0;
  const effectiveSeenTs = Math.max(seenTs, liveSeenRef.current, showingRows ? newestTs : 0);
  if (effectiveSeenTs > liveSeenRef.current) liveSeenRef.current = effectiveSeenTs;
  const unseen = unseenCountOf(merged, effectiveSeenTs);
  useEffect(() => {
    if (!showingRows || merged.length === 0) return;
    const newest = merged[0]?.ts ?? 0;
    if (newest > persistedSeenRef.current) {
      persistedSeenRef.current = newest;
      pendingSeenRef.current = Math.max(pendingSeenRef.current, newest);
      const wait = SEEN_WRITE_THROTTLE_MS - (Date.now() - lastSeenWriteAtRef.current);
      if (wait <= 0) {
        flushSeen();
      } else if (!seenTimerRef.current) {
        seenTimerRef.current = setTimeout(flushSeen, wait);
      }
    }
  }, [showingRows, merged, flushSeen]);

  const rawDetailTargets = useMemo(() => {
    const want = (open ? settings.bigRows : settings.smallRows) + DETAIL_ROWS_LOOKAHEAD;
    return distinctPayers(merged.slice(0, Math.min(want, DETAIL_ROWS_MAX)))
      .map(({ accountId, fanId }) => ({ aid: accountId, fanId }));
  }, [merged, open, settings.bigRows, settings.smallRows]);
  const rawDetailKey = useMemo(
    () => rawDetailTargets.map(({ aid, fanId }) => `${aid}:${fanId}`).join("\0"),
    [rawDetailTargets],
  );
  const [, bumpDetailTargets] = useState(0);
  const detailStateRef = useRef({
    key: rawDetailKey,
    targets: rawDetailTargets,
    lastEventAt: -Infinity,
    deferring: false,
    deferStartedAt: -Infinity,
  });
  const dst = detailStateRef.current;
  const detailChanged = rawDetailKey !== dst.key;
  const now = Date.now();
  const maxWaitReached = dst.deferring && now - dst.deferStartedAt >= DETAIL_BURST_MAX_WAIT_MS;
  const shouldDeferDetail = detailChanged
    && !maxWaitReached
    && (dst.deferring || now - dst.lastEventAt < DETAIL_BURST_SETTLE_MS);
  const detailTargets = detailChanged ? (shouldDeferDetail ? dst.targets : rawDetailTargets) : dst.targets;
  useEffect(() => {
    const st = detailStateRef.current;
    if (!detailChanged) {
      if (!st.deferring) st.targets = rawDetailTargets;
      return;
    }
    if (!shouldDeferDetail) {
      st.key = rawDetailKey;
      st.targets = rawDetailTargets;
      st.lastEventAt = Date.now();
      st.deferring = false;
      st.deferStartedAt = -Infinity;
      return;
    }
    const tNow = Date.now();
    if (!st.deferring) st.deferStartedAt = tNow;
    st.deferring = true;
    st.lastEventAt = tNow;
    const remaining = Math.max(0, DETAIL_BURST_MAX_WAIT_MS - (tNow - st.deferStartedAt));
    const wait = Math.min(DETAIL_BURST_SETTLE_MS, remaining);
    const t = setTimeout(() => {
      st.key = rawDetailKey;
      st.targets = rawDetailTargets;
      st.lastEventAt = Date.now();
      st.deferring = false;
      st.deferStartedAt = -Infinity;
      bumpDetailTargets((n) => n + 1);
    }, wait);
    return () => clearTimeout(t);
  }, [rawDetailKey, rawDetailTargets, detailChanged, shouldDeferDetail]);

  const detailTargetKeys = useMemo(
    () => new Set(detailTargets.map(({ aid, fanId }) => `${aid}:${fanId}`)),
    [detailTargets],
  );
  const detailTargetKeysRef = useRef(detailTargetKeys);
  detailTargetKeysRef.current = detailTargetKeys;

  const qc = useQueryClient();
  const [chatsCacheTick, bumpChatsCacheTick] = useSyncTick();
  const cachedChatsRef = useRef<{ rows: Map<string, OFChatItem>; freshKeys: Set<string>; nextExpiryAt: number }>({
    rows: new Map(),
    freshKeys: new Set(),
    nextExpiryAt: Infinity,
  });
  const chatsTickQueuedRef = useRef(false);
  const chatsDirtyWhileEmptyRef = useRef(false);
  const queryTargetsRef = useRef(new Map<string, Map<string, { row: OFChatItem; live: boolean }>>());
  useEffect(() => qc.getQueryCache().subscribe((e) => {
    if (e.query.queryKey?.[0] !== "chats" || e.type !== "updated") return;
    const targets = detailTargetKeysRef.current;
    if (targets.size === 0) {
      chatsDirtyWhileEmptyRef.current = true;
      return;
    }
    const qh = e.query.queryHash;
    const prevByQuery = queryTargetsRef.current.get(qh);
    let changed = false;
    const data = e.query.state.data as { pages?: { rows?: OFChatItem[] }[] } | undefined;
    const fresh = Date.now() - e.query.state.dataUpdatedAt < CACHED_ROW_FRESH_MS;
    const seen = new Map<string, { row: OFChatItem; live: boolean }>();
    for (const p of data?.pages ?? []) {
      for (const c of p.rows ?? []) {
        const aid = c.__accountId ?? "";
        if (!aid || c.withUser?.id == null) continue;
        const key = `${aid}:${c.withUser.id}`;
        if (!targets.has(key)) continue;
        const live = fresh && !!c.lastMessage;
        const cur = seen.get(key);
        if (!cur || live || !cur.live) seen.set(key, { row: c, live });
      }
    }
    for (const [k, entry] of seen) {
      const old = prevByQuery?.get(k);
      if (!old || old.row !== entry.row || old.live !== entry.live) {
        changed = true;
        break;
      }
    }
    if (!changed && prevByQuery) {
      for (const k of prevByQuery.keys()) {
        if (targets.has(k) && !seen.has(k)) { changed = true; break; }
      }
    }
    if (seen.size > 0) queryTargetsRef.current.set(qh, seen);
    else queryTargetsRef.current.delete(qh);
    if (!changed) return;
    if (!focusManager.isFocused()) { missedWhileHiddenRef.current = true; return; }
    if (chatsTickQueuedRef.current) return;
    chatsTickQueuedRef.current = true;
    scheduleDeferredNotify(() => {
      chatsTickQueuedRef.current = false;
      bumpChatsCacheTick();
    });
  }), [qc, bumpChatsCacheTick]);

  useEffect(() => {
    if (!visible || !missedWhileHiddenRef.current) return;
    missedWhileHiddenRef.current = false;
    bumpHistory();
    bumpChatsCacheTick();
  }, [visible, bumpHistory, bumpChatsCacheTick]);

  const cachedChats = useMemo(() => {
    const chatsQueries = qc.getQueryCache().findAll({ queryKey: ["chats"] });
    if (chatsQueries.length === 0 && !chatsDirtyWhileEmptyRef.current && chatsCacheTick === 0 && cachedChatsRef.current.rows.size > 0) {
      return cachedChatsRef.current;
    }
    chatsDirtyWhileEmptyRef.current = false;
    type Page = { rows: OFChatItem[] };
    type Infinite = { pages?: Page[] };
    const map = new Map<string, OFChatItem>();
    const freshKeys = new Set<string>();
    const freshExpiryByKey = new Map<string, number>();
    const nextByQuery = new Map<string, Map<string, { row: OFChatItem; live: boolean }>>();
    const now = Date.now();
    const filterByTargets = detailTargetKeys.size > 0;
    for (const q of chatsQueries) {
      const data = q.state.data as Infinite | undefined;
      // ["chats"] is restored from IDB: a row from an old session must not stand in for the live detail read.
      const expiresAt = q.state.dataUpdatedAt + CACHED_ROW_FRESH_MS;
      const fresh = now < expiresAt;
      const seen = new Map<string, { row: OFChatItem; live: boolean }>();
      for (const p of data?.pages ?? []) {
        for (const c of p.rows ?? []) {
          const aid = c.__accountId ?? "";
          if (!aid || c.withUser?.id == null) continue;
          const key = `${aid}:${c.withUser.id}`;
          if (filterByTargets && !detailTargetKeys.has(key)) continue;
          const live = fresh && !!c.lastMessage;
          const cur = seen.get(key);
          if (!cur || live || !cur.live) seen.set(key, { row: c, live });
          if (live) {
            const prevExp = freshExpiryByKey.get(key) ?? 0;
            if (expiresAt > prevExp) freshExpiryByKey.set(key, expiresAt);
          }
          if (!live && freshKeys.has(key)) continue;
          map.set(key, c);
          if (live) freshKeys.add(key);
        }
      }
      if (seen.size > 0) nextByQuery.set(q.queryHash, seen);
    }
    queryTargetsRef.current = nextByQuery;
    let nextExpiryAt = Infinity;
    for (const exp of freshExpiryByKey.values()) if (exp < nextExpiryAt) nextExpiryAt = exp;
    const prev = cachedChatsRef.current;
    if (
      map.size === prev.rows.size
      && freshKeys.size === prev.freshKeys.size
      && nextExpiryAt === prev.nextExpiryAt
      && [...map].every(([k, v]) => prev.rows.get(k) === v)
      && [...freshKeys].every((k) => prev.freshKeys.has(k))
    ) {
      return prev;
    }
    const next = { rows: map, freshKeys, nextExpiryAt };
    cachedChatsRef.current = next;
    return next;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qc, chatsCacheTick, detailTargetKeys]);

  useEffect(() => {
    if (!Number.isFinite(cachedChats.nextExpiryAt)) return;
    const ms = Math.max(0, cachedChats.nextExpiryAt - Date.now()) + 1;
    const timer = setTimeout(() => {
      if (focusManager.isFocused()) bumpChatsCacheTick();
      else missedWhileHiddenRef.current = true;
    }, ms);
    return () => clearTimeout(timer);
  }, [cachedChats.nextExpiryAt, bumpChatsCacheTick]);

  const chatQueryDefs = useMemo(
    () => detailTargets.map(({ aid, fanId }) => ({
      queryKey: ["chat-detail", aid, fanId] as const,
      queryFn: () => relay.get<OFChatItem>(
        // background: up to 12 OF calls per account re-fired on each SSE money event; 'user' priority would crowd out real clicks in the per-account lane.
        `/api/of/v2/chats/${fanId}`, { accountId: aid, priority: "background" },
      ),
      enabled: hydrated && !cachedChats.freshKeys.has(`${aid}:${fanId}`),
      staleTime: 60_000,
      refetchOnWindowFocus: false,
    })),
    [detailTargets, hydrated, cachedChats.freshKeys],
  );
  const chatQueries = useQueries({ queries: chatQueryDefs });

  const attribQueryDefs = useMemo(
    () => detailTargets.map(({ aid, fanId }) => ({
      queryKey: ["money-rail-attrib", aid, fanId] as const,
      queryFn: () => relay.get<AttributionResponse>(
        `/admin/messages/${encodeURIComponent(aid)}/${fanId}/attribution?limit=1`,
      ),
      enabled: hydrated,
      staleTime: 30_000,
      refetchOnWindowFocus: false,
    })),
    [detailTargets, hydrated],
  );
  const attribQueries = useQueries({ queries: attribQueryDefs });

  const chatDatas = useStableRefs(chatQueries.map((q) => q.data));
  const attribDatas = useStableRefs(attribQueries.map((q) => q.data));
  const prevRepliesRef = useRef<Map<string, ReplyState>>(new Map());
  const replyStates = useMemo(() => {
    const prev = prevRepliesRef.current;
    const map = new Map<string, ReplyState>();
    let same = true;
    detailTargets.forEach((t, i) => {
      const key = `${t.aid}:${t.fanId}`;
      const cached = cachedChats.rows.get(key) ?? null;
      const detail = cachedChats.freshKeys.has(key) ? null : (chatDatas[i] ?? null);
      const st = replyStateOf(detail, cached, t.aid, lastOutboundOf(attribDatas[i]));
      if (st) {
        const old = prev.get(key);
        const kept = old && sameReplyState(old, st) ? old : st;
        if (kept !== old) same = false;
        map.set(key, kept);
      } else if (prev.has(key)) {
        same = false;
      }
    });
    if (same && map.size === prev.size) return prev;
    prevRepliesRef.current = map;
    return map;
  }, [chatDatas, attribDatas, detailTargets, cachedChats]);

  // Rate-limited per fan: OF can echo the old lastMessage briefly after a send, so an unguarded invalidate would spin.
  const refreshedAtRef = useRef<Map<string, number>>(new Map());
  useEffect(() => {
    if (!visible) return;
    const now = Date.now();
    // Iterate detailTargets, never parse the aid:fanId string: react-query hashes 12345 and "12345" differently, so rebuilt ids miss Fansly/OF keys.
    for (const { aid, fanId } of detailTargets) {
      const key = `${aid}:${fanId}`;
      const st = replyStates.get(key);
      if (!st?.stale) continue;
      const last = refreshedAtRef.current.get(key) ?? 0;
      if (now - last < DETAIL_REFRESH_MIN_GAP_MS) continue;
      refreshedAtRef.current.set(key, now);
      void qc.invalidateQueries({ queryKey: ["chat-detail", aid, fanId] });
      // The attribution row lands a beat after the optimistic patch; refetch or the previous message's automation_kind sticks.
      void qc.invalidateQueries({ queryKey: ["money-rail-attrib", aid, fanId] });
    }
  }, [replyStates, detailTargets, qc, visible]);

  const anyLoading = listQueries.some((q) => q.isLoading);

  return { targetAccountIds, merged, unseen, replyStates, anyRefreshing, anyLoading };
}
