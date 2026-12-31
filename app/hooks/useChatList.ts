"use client";


import { useCallback, useEffect, useMemo, useReducer, useRef, useSyncExternalStore } from "react";
import {
  focusManager,
  hashKey,
  keepPreviousData,
  replaceEqualDeep,
  useInfiniteQuery,
  useQueryClient,
  type InfiniteData,
  type Query,
  type QueryClient,
  type QueryKey,
} from "@tanstack/react-query";

import { useScope, type Scope } from "@/contexts/ScopeContext";
import { eventBus } from "@/lib/events";
import { scheduleStoreNotify } from "@/lib/frameNotify";
import { cellMode } from "@/lib/cellFlag";
import { onResumeWarm } from "@/lib/viewLease";
import { resyncPending } from "@/lib/resyncMark";
import { isDeepRefused, isExpiredSession, isRateLimited, isUnknownAccount, relay, relayFocus, RelayError, type OFChatItem, type OFChatsResp, type AccountMeta } from "@/lib/relay";
import { accountWaitKey, controlWatch } from "@/lib/controlWait";
import { askCells, cellBundle, cellIsDown, cellScopeToken, currentCellMap, forgetCellInbox, noteAccountRead, useCellMap, useInboxCellStatus } from "@/lib/cellMap";
import { accountsWithoutToken, actorOfToken, answeredAccounts, bundleChats, cellSort, cellToken, loadingAccounts, mergeCellRows, nextCellCursors, spliceHead, tokenOf, type CellMap } from "@/lib/cellInbox";
import { resyncAction } from "@/lib/cellBusReducer";
import { invalidateVaultQueries } from "@/lib/vaultInvalidation";
import { CHATS_PAGE } from "@/lib/screenBundle";
import { bundleSplitInboxes, seedSplitInbox } from "@/lib/splitInbox";
import {
  chatAccountOf, chatRowKey, commitChatPages, compareChats, completeUnreadView, decodeChatsKey, isLiveView, localSeq, replayCachedPage,
  type StampedPage, type UnreadView,
} from "@/lib/chatsCache";
import { useModelGroupMember, useModelGroups } from "@/contexts/ModelGroupContext";
import { relayNow, relayOffsetKnown } from "@/lib/ageClock";
import { isUnreadChat } from "@/lib/chatUnread";
import { platformHonours, type ChatListFilter } from "@/lib/chatFilters";
import { accountPlatform, type AccountPlatform } from "@/lib/platform";
import { perfDelivered, perfError, perfLog, perfOpId, perfPaintPending } from "@/lib/perfLog";
import { waitCauses } from "@/lib/perfSpans";
import { directIds, markDirect, markUnknown, seenNow, unknownIds, useUnknownAccounts, type Seen } from "@/lib/unknownAccounts";
import { extendQueryResult } from "@/lib/extendQueryResult";
import { useAccounts, usePlatformAccounts } from "./useAccounts";
import { useAccountPlatform } from "./useCan";
import { cachedAccountRow, useRosterRef, type RosterSourceLike } from "./useAccountRow";
import { enrichWithUsers } from "./fanNames";
import { seedThreadHeads, type ThreadHead } from "./useChatMessagesLocal";
import {
  initialLoadMore, isExplicitCaller, listCaller, listPriority, loadMoreReducer, mayAutoPage, pendingFor, startedBy, type Busy, type ListCaller, type LoadMoreAction, type Pending,
} from "./chatListLoadMore";

const PAGE_SIZE = CHATS_PAGE;
const CHATS_STALE_MS = 30_000;
const chatsStaleTime = (query: { state: { data?: InfiniteData<StampedPage> } }) =>
  query.state.data?.pages[0]?.truncated ? 0 : CHATS_STALE_MS;
export const UNREAD_REFRESH_PATH = "/api/of/v2/chats/unread-refresh";
export const UNREAD_CLICK_REPAINT_MS = 6_000;

export function shareChatPages(prev: unknown, next: unknown): unknown {
  const p = prev as InfiniteData<StampedPage> | undefined;
  const n = next as InfiniteData<StampedPage> | undefined;
  if (!p?.pages || !n?.pages) return replaceEqualDeep(prev, next);
  if (p === n) return p;
  const old = new Map<string, OFChatItem>();
  for (const pg of p.pages) for (const c of pg.rows) old.set(chatRowKey(c), c);
  let allSame = p.pages.length === n.pages.length;
  const pages = n.pages.map((pg, i) => {
    const was = p.pages[i];
    if (pg === was) return was;
    let same = !!was && was.hasMore === pg.hasMore && was.session === pg.session && was.scanned === pg.scanned &&
      !was.partial === !pg.partial &&
      !was.truncated === !pg.truncated &&
      replaceEqualDeep(was.splitVersions, pg.splitVersions) === was.splitVersions &&
      replaceEqualDeep(was.missing, pg.missing) === was.missing &&
      replaceEqualDeep(was.cellCursors, pg.cellCursors) === was.cellCursors &&
      replaceEqualDeep(was.moreAccounts, pg.moreAccounts) === was.moreAccounts &&
      was.rows.length === pg.rows.length;
    const rows = pg.rows.map((c, j) => {
      const prevRow = old.get(chatRowKey(c));
      const row = prevRow ? replaceEqualDeep(prevRow, c) : c;
      if (same && was.rows[j] !== row) same = false;
      return row;
    });
    if (same) return was;
    allSame = false;
    return { ...pg, rows };
  });
  const pageParams = replaceEqualDeep(p.pageParams, n.pageParams);
  if (allSame && pageParams === p.pageParams) return p;
  return { ...n, pages, pageParams };
}
const POLL_MS = 90_000;
const HIDDEN_POLL_MS = 5 * 60_000;
export const IDLE_POLL_MS = 30_000;
const RETURN_GAP_MS = 5_000;

export function headPollDelay(s: { paused: boolean; hidden: boolean; connected: boolean; idlePoll: boolean }): number | null {
  if (s.paused) return s.idlePoll ? IDLE_POLL_MS : null;
  if (s.hidden && s.connected) return null;
  return s.hidden || s.connected ? HIDDEN_POLL_MS : POLL_MS;
}

export type { ChatListFilter } from "@/lib/chatFilters";
export type ChatListOrder = "recent" | "old";

interface ChatListParams {
  filter?: ChatListFilter | null;
  listId?: string | null;
  query?: string | null;
  limit?: number;
  order?: ChatListOrder;
  enabled?: boolean;
}

export function normalizeChats(resp: OFChatsResp, accountId: string): OFChatItem[] {
  const list = resp.list || resp.chats || [];
  return list.map((c) => {
    const cnt =
      (c as OFChatItem & { unreadMessagesCount?: number }).unreadMessagesCount ?? 0;
    return {
      ...c,
      __accountId: accountId,
      // OF sends a count; the app reads `hasUnread`, derived here so every consumer sees one flag.
      unreadMessagesCount: cnt,
      hasUnread: cnt > 0 || !!c.hasUnread,
    };
  });
}

const SESSION = Math.random().toString(36).slice(2);
const NO_FAILED: ReadonlySet<string> = new Set();

export function cachedUnreadView(qc: QueryClient, key: QueryKey): UnreadView | null {
  return completeUnreadView(qc.getQueryData(key), SESSION);
}

export function useCachedChatPages(key: QueryKey): InfiniteData<StampedPage> | undefined {
  const qc = useQueryClient();
  const hash = hashKey(key);
  const subscribe = useCallback((cb: () => void) => qc.getQueryCache().subscribe((e) => {
    if (e.query.queryHash === hash && e.type !== "observerAdded" && e.type !== "observerRemoved") {
      scheduleStoreNotify(cb);
    }
  }), [qc, hash]);
  const get = useCallback(() => qc.getQueryCache().get(hash)?.state.data as InfiniteData<StampedPage> | undefined, [qc, hash]);
  return useSyncExternalStore(subscribe, get, get);
}

export function listPaintKey(
  scope: ReturnType<typeof useScope>["scope"],
  filter: ChatListParams["filter"],
  listId: ChatListParams["listId"],
  query: ChatListParams["query"],
): string {
  const scopeKey = scope.kind === "model" ? `model:${scope.accountId}` : "all";
  return `chat.list:${scopeKey}:${filter ?? ""}:${listId ?? ""}:${query ?? ""}`;
}

type ScannedChatsResponse = OFChatsResp & {
  scanned?: number; split_version?: string; localChecked?: true; threadHeads?: ThreadHead[];
};

function readChatPage(resp: ScannedChatsResponse, accountId: string, qc: QueryClient, roster: RosterSourceLike) {
  const rows = normalizeChats(resp, accountId);
  seedThreadHeads(qc, accountId, rows, resp.threadHeads);
  void enrichWithUsers(rows, accountId, qc, roster, !!resp.localChecked).catch(() => {});
  return { rows, hasMore: !!resp.hasMore, scanned: resp.scanned ?? rows.length, splitVersion: resp.split_version };
}

async function fetchPage(
  scope: ReturnType<typeof useScope>["scope"],
  readFrom: readonly string[],
  offset: number,
  filter: ChatListParams["filter"],
  listId: ChatListParams["listId"],
  query: ChatListParams["query"],
  limit: number,
  qc: QueryClient,
  // `priority` is explicit, never ambient: untagged calls default to 'user' relay-side and eat a reserved per-account user slot.
  { roster, refresh = false, retryCells = refresh, priority = "user", order = "recent", signal, caller = "auto", intent, cellCursors, deferAnswer, queryKey }: {
    roster: RosterSourceLike;
    refresh?: boolean;
    retryCells?: boolean;
    priority?: "user" | "background";
    order?: ChatListOrder;
    signal?: AbortSignal;
    caller?: ListCaller;
    intent?: "explicit";
    cellCursors?: Record<string, number>;
    deferAnswer?: (settle: (merged: boolean) => void) => void;
    queryKey?: QueryKey;
  },
): Promise<StampedPage> {
  const qs = new URLSearchParams();
  qs.set("limit", String(limit));
  qs.set("offset", String(offset));
  qs.set("order", order);
  const sort = order === "old" ? (a: OFChatItem, b: OFChatItem) => compareChats(b, a) : compareChats;
  if (filter) qs.set("filter", filter);
  if (listId) qs.set("list_id", listId);
  if (query) qs.set("query", query);
  const path = `/api/of/v2/chats?${qs.toString()}`;
  const opId = perfOpId("chat.list");
  const tag = { caller, ...(intent ? { intent } : {}), up: [opId] };
  const stamp = { session: SESSION, askedAt: relayNow(), askedSeq: localSeq(), ...(relayOffsetKnown() ? {} : { askedAtGuess: true as const }) };
  if (readFrom.length === 0) return { rows: [], hasMore: false, moreAccounts: [], scanned: 0, ...stamp };

  perfLog(opId, "chat.list", "requested", {
    scope: scope.kind, offset, limit, filter, hasList: !!listId, query,
    phase: offset === 0 ? "initial" : "page",
    accountCount: scope.kind === "all" ? readFrom.length : 1,
  });
  if (offset === 0 && priority === "user") {
    perfPaintPending(listPaintKey(scope, filter, listId, query), opId);
  }
  const seen = seenNow();

  if (scope.kind === "model") {
    const [accountId] = readFrom;
    const accountRow = cellMode() ? cachedAccountRow(qc, typeof roster === "function" ? roster() : roster, accountId) : null;
    const platform = accountRow ? accountPlatform(accountRow) : null;
    const watch = cellMode() ? controlWatch([accountWaitKey(accountId)]) : null;
    try {
      const resp = await relay.get<ScannedChatsResponse>(
        path, { accountId, priority, ...tag }, signal, { refresh },
      );
      noteAccountRead(accountId, undefined, false, platform);
      const page = readChatPage(resp, accountId, qc, roster);
      const { rows, hasMore, scanned, splitVersion } = page;
      perfDelivered(opId, "chat.list", { count: rows.length, hasMore });
      return {
        rows: rows.sort(sort), hasMore, moreAccounts: hasMore ? [accountId] : [], scanned, ...stamp,
        ...(splitVersion ? { splitVersions: { [accountId]: splitVersion } } : {}),
      };
    } catch (err) {
      perfError(opId, "chat.list", listErrorMeta(err));
      markIfUnknown(accountId, err, seen);
      noteAccountRead(accountId, err, watch?.waited(), platform);
      throw err;
    } finally {
      watch?.end();
    }
  }

  const cells = cellMode() ? currentCellMap() : null;
  if (cells) {
    const bundle = !filter && !listId && !query && order === "recent" && limit === PAGE_SIZE && !refresh && intent !== "explicit";
    const ids = cellCursors ? readFrom.filter((id) => cellCursors[id] !== undefined) : readFrom;
    const cellQuery = queryKey ? qc.getQueryCache().find({ queryKey, exact: true }) : undefined;
    const page = await fetchCellsPage(cells, ids, offset, qs, qc, roster,
      { bundle, refresh, retryCells, priority, order, signal, tag, cellCursors, limit, seen, deferAnswer, cellQuery });
    perfDelivered(opId, "chat.list", {
      count: page.rows.length, hasMore: page.hasMore, accountCount: readFrom.length, failed: page.missing?.length ?? 0,
    });
    return { ...page, ...stamp };
  }

  const focus = relayFocus();
  const results = await Promise.allSettled(
    readFrom.map(async (accountId) => {
      const r = await relay.get<ScannedChatsResponse>(
        path, { accountId, priority: accountId === focus ? priority : "background", ...tag }, signal, { refresh },
      );
      return readChatPage(r, accountId, qc, roster);
    }),
  );
  signal?.throwIfAborted();
  const refused = results.find((r): r is PromiseRejectedResult =>
    r.status === "rejected" && (isDeepRefused(r.reason) || (offset > 0 && isRateLimited(r.reason))));
  if (refused) {
    perfError(opId, "chat.list", listErrorMeta(refused.reason));
    throw refused.reason;
  }
  const merged: OFChatItem[] = [];
  let scanned = 0;
  const moreAccounts: string[] = [];
  const missing: string[] = [];
  const splitVersions: [string, string][] = [];
  results.forEach((r, i) => {
    if (r.status === "fulfilled") {
      merged.push(...r.value.rows);
      scanned += r.value.scanned;
      if (r.value.hasMore) moreAccounts.push(readFrom[i]);
      if (r.value.splitVersion) splitVersions.push([readFrom[i], r.value.splitVersion]);
    } else {
      missing.push(readFrom[i]);
      markIfUnknown(readFrom[i], r.reason, seen);
    }
  });
  const failed = missing.length;
  const anyMore = moreAccounts.length > 0;
  perfDelivered(opId, "chat.list", {
    count: merged.length, hasMore: anyMore, accountCount: readFrom.length, failed,
  });
  return {
    rows: merged.sort(sort), hasMore: anyMore, moreAccounts, scanned, ...stamp,
    ...(splitVersions.length ? { splitVersions: Object.fromEntries(splitVersions) } : {}),
    ...(failed ? { partial: true, missing } : {}),
  };
}

const listErrorMeta = (err: unknown) => ({
  message: (err as Error)?.message,
  ...(err instanceof RelayError ? { status: err.status } : {}),
});

type CellPart = { accountId: string; rows: OFChatItem[]; hasMore: boolean; scanned: number };

function markIfUnknown(accountId: string, err: unknown, seen: Seen): void {
  if (isUnknownAccount(err)) markUnknown(accountId, seen);
}

const cellUnreachable = (e: unknown) => cellIsDown(e) && !(e instanceof RelayError && typeof e.body === "object" && e.body !== null);

const trackedCellCaches = new WeakSet<ReturnType<QueryClient["getQueryCache"]>>();

async function fetchCellsPage(
  m: CellMap, readFrom: readonly string[], offset: number, qs: URLSearchParams, qc: QueryClient, roster: RosterSourceLike,
  { bundle, refresh, retryCells, priority, order, signal, tag, cellCursors, limit, seen, deferAnswer, cellQuery }: {
    bundle: boolean; refresh: boolean; retryCells: boolean; priority: "user" | "background"; order: ChatListOrder; signal?: AbortSignal;
    tag: { caller: ListCaller; intent?: "explicit"; up?: readonly string[] }; cellCursors?: Record<string, number>; limit: number; seen: Seen;
    deferAnswer?: (settle: (merged: boolean) => void) => void;
    cellQuery?: Query;
  },
): Promise<Omit<StampedPage, "session" | "askedAt" | "askedSeq">> {
  const cache = qc.getQueryCache();
  if (cellQuery && !trackedCellCaches.has(cache)) {
    trackedCellCaches.add(cache);
    cache.subscribe((event) => { if (event.type === "removed") forgetCellInbox(event.query); });
  }
  const focus = relayFocus();
  let refused: unknown = null;
  const expired = new Set<string>();
  const excluded = bundle ? directIds() : null;
  const results = await askCells<CellPart[]>(m, readFrom, signal, async ({ cell, accounts, signal: s }) => {
    const cursorOf = (id: string) => cellCursors?.[id] ?? offset;
    const bundled = bundle ? accounts.filter((id) => !excluded?.has(id)) : [];
    const first = cursorOf(bundled[0]);
    const canBundle = bundled.length > 0 && bundled.every((id) => cursorOf(id) === first);
    const parts: CellPart[] = [];
    let partial: string[] = [];
    let refreshing: string[] = [];
    let retryable: string[] = [];
    const direct = new Map<string, Promise<void>>();
    const settled = new Map<string, PromiseSettledResult<ScannedChatsResponse>>();
    const readDirect = (id: string) => {
      const search = new URLSearchParams(qs);
      search.set("offset", String(cursorOf(id)));
      direct.set(id, relay.get<ScannedChatsResponse>(
        `/api/of/v2/chats?${search}`, { accountId: id, priority: id === focus ? priority : "background", ...tag }, s, { refresh },
      ).then(
        (value) => { if (!s.aborted) settled.set(id, { status: "fulfilled", value }); },
        (reason: unknown) => { if (!s.aborted) settled.set(id, { status: "rejected", reason }); },
      ));
    };
    for (const id of accounts) {
      if (!canBundle || excluded?.has(id)) readDirect(id);
    }
    if (canBundle) {
      const answer = await cellBundle(m, cell, bundled, first, s, tag.caller, tag.up);
      s.throwIfAborted();
      const b = bundleChats(answer);
      if (first === 0 && cellScopeToken() === cellToken(m)) {
        for (const body of bundleSplitInboxes(answer)) {
          if (bundled.includes(body.account_id)) seedSplitInbox(qc, body.account_id, body);
        }
      }
      for (const id of b.gone) markUnknown(id, seen);
      for (const id of b.unsupported) {
        markDirect(id, seen);
        if (bundled.includes(id)) readDirect(id);
      }
      refreshing = b.refreshing;
      const cached = refreshing.length
        ? cellQuery?.state.data as InfiniteData<StampedPage, CellPageParam> | undefined
        : undefined;
      for (const c of b.chats) {
        const id = c.accountId;
        const cachedFans = new Map<string, OFChatItem>();
        let cachedRows: OFChatItem[] | undefined;
        if (cached && refreshing.includes(id)) {
          for (const [i, page] of cached.pages.entries()) {
            const param = cached.pageParams[i];
            const cursor = typeof param === "object" ? param.cellCursors[id] ?? param.offset : param;
            const rows = page.rows.filter((row) => row.__accountId === id);
            if (!page.truncated && cursor === cursorOf(id) && rows.length) {
              cachedRows = rows;
              break;
            }
            for (const row of rows) {
              const key = chatRowKey(row);
              if (!cachedFans.has(key)) cachedFans.set(key, row);
            }
          }
        }
        if (cachedRows) {
          parts.push({ accountId: id, rows: cachedRows, hasMore: false, scanned: 0 });
          continue;
        }
        const page = readChatPage(c.body as ScannedChatsResponse, id, qc, roster);
        const rows = cachedFans.size ? page.rows.map((row) => cachedFans.get(chatRowKey(row)) ?? row) : page.rows;
        parts.push({ ...page, accountId: id, rows });
      }
      const loaded = new Set(b.chats.map((c) => c.accountId));
      partial = bundled.filter((id) => !loaded.has(id) && !direct.has(id));
      retryable = b.retryable.filter((id) => !direct.has(id));
      for (const id of b.expired) expired.add(id);
    }
    if (direct.size && !s.aborted) {
      let stop: () => void;
      const deadline = new Promise<void>((resolve) => { stop = resolve; });
      s.addEventListener("abort", stop!, { once: true });
      try {
        await Promise.race([Promise.all(direct.values()), deadline]);
      } finally {
        s.removeEventListener("abort", stop!);
      }
    }
    signal?.throwIfAborted();
    if (!canBundle) s.throwIfAborted();
    const unreachable = accounts.map((id) => settled.get(id)).filter((r) => r?.status === "rejected" && cellUnreachable(r.reason));
    if (!canBundle && unreachable.length === accounts.length) throw (unreachable[0] as PromiseRejectedResult).reason;
    for (const id of direct.keys()) {
      const r = settled.get(id);
      if (r?.status === "fulfilled") {
        parts.push({ accountId: id, ...readChatPage(r.value, id, qc, roster) });
        continue;
      }
      partial.push(id);
      if (!r && s.aborted) retryable.push(id);
      if (r?.status === "rejected") {
        if (r.reason instanceof RelayError && isExpiredSession(r.reason.status, r.reason.upstreamStatus)) {
          expired.add(id);
        }
        markIfUnknown(id, r.reason, seen);
        if (isDeepRefused(r.reason) || (cursorOf(id) > 0 && isRateLimited(r.reason))) refused ??= r.reason;
      }
    }
    return { value: parts, partial, refreshing, retryable };
  }, { offset, followUp: deferAnswer !== undefined && tag.intent !== "explicit", deferAnswer, retry: retryCells, query: cellQuery });
  signal?.throwIfAborted();
  if (refused) throw refused;
  const parts = results.flatMap((r) => r.ok ? r.value : []);
  const missing = [...new Set(results.flatMap((r) => r.ok ? r.partial : r.accounts))];
  const sort = cellSort(order);
  const moreAccounts = [...new Set([...parts.filter((p) => p.hasMore).map((p) => p.accountId), ...missing.filter((id) => !expired.has(id))])];
  const page = {
    rows: mergeCellRows(parts.map((p) => p.rows), sort), hasMore: moreAccounts.length > 0, moreAccounts,
    scanned: parts.reduce((n, p) => n + p.scanned, 0), ...(missing.length ? { partial: true, missing } : {}),
  };
  return { ...page, cellCursors: nextCellCursors(page, offset, limit, cellCursors) };
}

export function prefetchModelChatList(
  qc: QueryClient,
  roster: RosterSourceLike,
  accountId: string,
  limit: number = PAGE_SIZE,
): Promise<void> {
  if (!accountId || unknownIds().has(accountId)) return Promise.resolve();
  const scope = { kind: "model", accountId } as const;
  const queryKey = chatsQueryKey("model", chatListAccountKey(scope, []), { limit });
  return qc.prefetchInfiniteQuery({
    queryKey,
    initialPageParam: 0,
    queryFn: ({ pageParam }) => {
      const offset = (pageParam as number) ?? 0;
      const kept = replayCachedPage(qc.getQueryState<InfiniteData<StampedPage>>(queryKey), offset, limit);
      if (kept) return kept;
      return fetchPage(scope, [accountId], offset, null, null, null, limit, qc, { roster, priority: "background", caller: "prefetch" });
    },
    // MUST mirror useChatList's infinite-query config: same key, a missing getNextPageParam fails the list to load.
    getNextPageParam: (lastPage: StampedPage, allPages: StampedPage[]) =>
      lastPage.hasMore ? allPages.length * limit : undefined,
    staleTime: chatsStaleTime,
    structuralSharing: commitChatPages(qc, queryKey, shareChatPages),
  });
}

function withHead(prev: InfiniteData<StampedPage> | undefined, head: StampedPage): InfiniteData<StampedPage> | undefined {
  if (!prev?.pages?.length) return prev;
  if ((prev.pages[0].askedSeq ?? -Infinity) > (head.askedSeq ?? -Infinity)) return prev;
  return { ...prev, pages: [head, ...prev.pages.slice(1)] };
}

function untilIdle(qc: QueryClient, hash: string): Promise<void> {
  return new Promise((resolve) => {
    const check = () => {
      const fetchStatus = qc.getQueryCache().get(hash)?.state.fetchStatus;
      if (fetchStatus && fetchStatus !== "idle") return;
      off();
      resolve();
    };
    const off = qc.getQueryCache().subscribe((e) => { if (e.query.queryHash === hash) check(); });
    check();
  });
}

type CellPageParam = number | { offset: number; cellCursors: Record<string, number> };

type ChatAccount = Pick<AccountMeta, "id" | "platform">;

function readFromIds(
  scope: Scope, accountIds: readonly string[], platformOf: (accountId: string) => AccountPlatform | null,
  filter: ChatListParams["filter"], listId: ChatListParams["listId"], unknown: ReadonlySet<string>,
): string[] {
  return (scope.kind === "model" ? [scope.accountId] : accountIds)
    .filter((id) => !unknown.has(id) && platformHonours(platformOf(id), filter, listId));
}

export async function refreshChatHead(
  qc: QueryClient, roster: RosterSourceLike, scope: Scope, accounts: readonly ChatAccount[],
): Promise<void> {
  const prefix = ["chats", scope.kind, chatListAccountKey(scope, accounts)];
  const matches = qc.getQueryCache().findAll({ queryKey: prefix });
  const platforms = new Map(accounts.map((a) => [a.id, accountPlatform(a)]));
  const platformOf = (id: string) => platforms.get(id) ?? null;
  await Promise.allSettled(matches.map(async (query) => {
    const { queryKey: key, queryHash } = query;
    await untilIdle(qc, queryHash);
    if (qc.getQueryCache().get(queryHash) !== query) return;
    if (!query.getObserversCount()) return query.invalidate();
    const { filter, listId, query: search, limit, order, gated } = decodeChatsKey(key);
    if (!(query.state.data as InfiniteData<StampedPage> | undefined)?.pages?.length || gated) return;
    const ids = readFromIds(scope, accounts.map((a) => a.id), platformOf, filter, listId, unknownIds());
    if (!ids.length) return;
    const head = await fetchPage(
      scope, ids, 0, filter, listId, search, limit, qc,
      { roster, priority: "background", order, caller: "warmup", queryKey: key },
    );
    qc.setQueryData<InfiniteData<StampedPage>>(key, (prev) => withHead(prev, head));
  }));
}

type HeadUpdate = (prev: InfiniteData<StampedPage> | undefined) => InfiniteData<StampedPage> | undefined;

function spliceInto(ids: readonly string[], head: StampedPage, order: ChatListOrder): HeadUpdate {
  const sort = cellSort(order);
  return (prev) => prev?.pages?.length
    ? { ...prev, pages: [spliceHead(prev.pages[0], head, new Set(ids), sort), ...prev.pages.slice(1)] }
    : prev;
}

async function repairPage(
  qc: QueryClient, roster: RosterSourceLike, query: Query, index: number, accounts: ReadonlySet<string>, intent?: "explicit",
): Promise<void> {
  const { limit, order, accountKey, filter, listId, query: search } = decodeChatsKey(query.queryKey);
  const data = query.state.data as InfiniteData<StampedPage, CellPageParam> | undefined;
  const page = data?.pages[index];
  const param = data?.pageParams[index];
  const unknown = unknownIds();
  const ids = page?.missing?.filter((id) => accounts.has(id) && !unknown.has(id) && page.cellCursors?.[id] !== undefined) ?? [];
  if (!page || !ids.length || !query.getObserversCount() || tokenOf(accountKey) !== cellScopeToken()) return;
  const cursor = typeof param === "object" ? param.offset : param ?? index * limit;
  const settlements: ((merged: boolean) => void)[] = [];
  let merged = false;
  try {
    const retry = await fetchPage({ kind: "all" }, ids, cursor, filter, listId, search, limit, qc,
      { roster, priority: "background", order, caller: "warmup", intent, queryKey: query.queryKey, deferAnswer: (settle) => settlements.push(settle),
        cellCursors: typeof param === "object" ? param.cellCursors : undefined });
    if (tokenOf(accountKey) !== cellScopeToken() || qc.getQueryCache().get(query.queryHash) !== query) return;
    const sort = cellSort(order);
    qc.setQueryData<InfiniteData<StampedPage, CellPageParam>>(query.queryKey, (prev) => {
      const current = prev?.pages[index];
      if (!prev || !current || current.askedSeq !== page.askedSeq
        || replaceEqualDeep(param, prev.pageParams[index]) !== param) return prev;
      const pages = prev.pages.map((prior, i) => i === index ? spliceHead(prior, retry, new Set(ids), sort) : prior);
      merged = true;
      return { ...prev, pages };
    });
  } finally {
    for (const settle of settlements) settle(merged);
  }
}

export async function followUpCellPage(
  qc: QueryClient, roster: RosterSourceLike, accounts: ReadonlySet<string>, offset: number, pendingQuery?: Query,
): Promise<void> {
  const queries = pendingQuery ? [pendingQuery] : qc.getQueryCache().findAll({ queryKey: ["chats", "all"] });
  await Promise.allSettled(queries.map(async (query) => {
    const k = decodeChatsKey(query.queryKey);
    if ((!pendingQuery && !k.unfiltered) || !query.getObserversCount() || tokenOf(k.accountKey) !== cellScopeToken()) return;
    await untilIdle(qc, query.queryHash);
    await repairPage(qc, roster, query, offset / k.limit, accounts);
  }));
}

export async function spliceCellHeads(
  qc: QueryClient, roster: RosterSourceLike, accounts: ReadonlySet<string>, placed: ReadonlySet<string> | null,
): Promise<void> {
  await Promise.allSettled(qc.getQueryCache().findAll({ queryKey: ["chats", "all"] }).map(async (query) => {
    const k = decodeChatsKey(query.queryKey);
    const unknown = unknownIds();
    const platformOf = (id: string) => {
      const row = cachedAccountRow(qc, typeof roster === "function" ? roster() : roster, id);
      return row ? accountPlatform(row) : null;
    };
    const ids = readFromIds({ kind: "all" }, k.accountKey.split(",").filter((id) => accounts.has(id)), platformOf, k.filter, k.listId, unknown);
    if (resyncAction(query.queryKey, accounts, placed) === "skip") return;
    await untilIdle(qc, query.queryHash);
    const data = query.state.data as InfiniteData<StampedPage> | undefined;
    const tail = data && data.pages.length > 1 ? data.pages.at(-1) : undefined;
    const missing = tail?.missing?.filter((id) => accounts.has(id) && !unknown.has(id) && tail.cellCursors?.[id] !== undefined) ?? [];
    const action = resyncAction(query.queryKey, accounts, placed, missing.length > 0);
    if ((placed && (action === "invalidate" || !k.unfiltered)) || !query.getObserversCount() || !data?.pages.length) {
      return invalidateVaultQueries(qc, { queryKey: query.queryKey, exact: true });
    }
    const head = fetchPage({ kind: "all" }, ids, 0, k.filter, k.listId, k.query, k.limit, qc,
      { roster, priority: "background", order: k.order, caller: "warmup", intent: placed ? undefined : "explicit", queryKey: query.queryKey }).then((page) =>
      qc.setQueryData<InfiniteData<StampedPage>>(query.queryKey, spliceInto(ids, page, k.order)));
    if (action === "retryTail" && tail) {
      await Promise.allSettled([head, repairPage(qc, roster, query, data.pages.length - 1, accounts, "explicit")]);
    } else {
      await head;
    }
  }));
}

// Head page only, not refetchInterval: that re-walks every loaded page (a multi-account fan-out each), ~27% of inbox list traffic.
function useHeadPagePoll(args: {
  enabled: boolean;
  queryKey: QueryKey;
  fetchHead: () => Promise<HeadUpdate>;
  live: () => boolean;
}) {
  const qc = useQueryClient();
  const latest = useRef(args);
  latest.current = args;
  const nudge = useRef(() => {});

  const { enabled, queryKey } = args;
  const keyHash = hashKey(queryKey);

  useEffect(() => {
    if (!enabled) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cancelled = false;

    let inFlight = false;
    let lastRun = qc.getQueryState(queryKey)?.dataUpdatedAt || Date.now();
    let dueAt = Infinity;
    let armedMs = Infinity;

    const tick = async (): Promise<void> => {
      const { queryKey: key, fetchHead } = latest.current;
      const state = qc.getQueryState(key);
      if (state && state.fetchStatus !== "idle") return;
      if (!(state?.data as InfiniteData<StampedPage> | undefined)?.pages?.length) {
        void qc.refetchQueries({ queryKey: key, exact: true });
        return;
      }
      try {
        const update = await fetchHead();
        if (cancelled) return;
        qc.setQueryData<InfiniteData<StampedPage>>(key, update);
      } catch {
      }
    };

    const view = decodeChatsKey(queryKey);
    const idlePoll = isLiveView(view);
    const warmOnReturn = view.unfiltered && view.order === "recent" && view.limit === PAGE_SIZE;
    let returnTimer: ReturnType<typeof setTimeout> | undefined;
    let returning = false;
    const delay = () => headPollDelay({
      paused: eventBus.isPaused(),
      hidden: typeof document !== "undefined" && document.hidden,
      connected: latest.current.live(),
      idlePoll,
    });
    const schedule = (immediate = false) => {
      if (cancelled || inFlight || returning) return;
      const ms = delay();
      if (ms === null) {
        if (timer) clearTimeout(timer);
        timer = undefined;
        armedMs = Infinity;
        return;
      }
      if (immediate) {
        run(true);
        return;
      }
      const at = Date.now() + ms;
      if (timer && ms <= armedMs && at >= dueAt) return;
      if (timer) clearTimeout(timer);
      dueAt = at;
      armedMs = ms;
      timer = setTimeout(run, ms);
    };
    const run = (forced = false) => {
      if (inFlight) return;
      if (timer) clearTimeout(timer);
      timer = undefined;
      armedMs = Infinity;
      if (returning) return;
      if (!forced && delay() === null) return;
      inFlight = true;
      lastRun = Date.now();
      void tick().catch(() => {}).then(() => {
        inFlight = false;
        if (!cancelled) schedule();
      });
    };
    const returnGap = () => (latest.current.live() && !eventBus.isPaused() ? HIDDEN_POLL_MS : RETURN_GAP_MS);
    const onReturn = () => {
      if (returning) return;
      if (document.visibilityState !== "visible") {
        clearTimeout(returnTimer);
        schedule();
        return;
      }
      clearTimeout(returnTimer);
      returnTimer = setTimeout(() => schedule(Date.now() - lastRun >= returnGap()), 0);
    };
    const onPageShow = (event: PageTransitionEvent) => { if (event.persisted) onReturn(); };
    const offResume = warmOnReturn ? onResumeWarm((warm) => {
      clearTimeout(returnTimer);
      clearTimeout(timer);
      timer = undefined;
      armedMs = Infinity;
      returning = true;
      void warm.then((covered) => {
        returning = false;
        if (cancelled) return;
        if (covered) lastRun = Date.now();
        schedule(!covered && document.visibilityState === "visible" && Date.now() - lastRun >= returnGap());
      });
    }) : () => {};

    nudge.current = () => { if (!cancelled) run(true); };
    schedule();
    const offFocus = focusManager.subscribe(() => queueMicrotask(() => schedule()));
    const offSse = eventBus.onStateChange(() => schedule());
    document.addEventListener("visibilitychange", onReturn);
    window.addEventListener("focus", onReturn);
    window.addEventListener("pageshow", onPageShow);
    return () => {
      cancelled = true;
      nudge.current = () => {};
      if (timer) clearTimeout(timer);
      clearTimeout(returnTimer);
      offResume();
      offFocus();
      offSse();
      document.removeEventListener("visibilitychange", onReturn);
      window.removeEventListener("focus", onReturn);
      window.removeEventListener("pageshow", onPageShow);
    };
  }, [enabled, keyHash, qc]);
  return nudge;
}

export function chatListAccountKey(scope: Scope, accounts: ReadonlyArray<{ id: string }>): string {
  const key = scope.kind === "model" ? scope.accountId : accounts.map((a) => a.id).sort().join(",");
  const token = cellScopeToken();
  return token ? `${key},${token}` : key;
}

export function placeholderForView<T extends { rows: OFChatItem[] }>(
  prev: InfiniteData<T> | undefined, prevKey: readonly unknown[], nextKey: readonly unknown[],
): InfiniteData<T> | undefined {
  if (!prev) return prev;
  const from = decodeChatsKey(prevKey);
  const to = decodeChatsKey(nextKey);
  if (from.listId !== to.listId || from.query !== to.query || from.order !== to.order) return undefined;
  if (from.filter === to.filter || to.filter === null) return prev;
  if (to.filter !== "unread") return undefined;
  const pages = prev.pages.map((page) => {
    const rows = page.rows.filter(isUnreadChat);
    return rows.length === page.rows.length ? page : { ...page, rows };
  });
  return pages.some((page) => page.rows.length) ? { ...prev, pages } : undefined;
}

export function chatsQueryKey(
  scopeKind: Scope["kind"], accountKey: string,
  { filter = null, listId = null, query = null, limit = PAGE_SIZE, order = "recent", gated = false }:
    Omit<ChatListParams, "enabled"> & { gated?: boolean } = {},
) {
  return ["chats", scopeKind, accountKey, filter ?? null, listId ?? null, query ?? null, limit,
    ...(order === "recent" && !gated ? [] : [order]), ...(gated ? [true] as const : [])] as const;
}

export function useChatList(params: ChatListParams = {}) {
  const { scope } = useScope();
  const accounts = usePlatformAccounts(undefined, cellMode());
  const scopedId = scope.kind === "model" ? scope.accountId : null;
  const accountsQuery = useAccounts();
  const knownAccounts = accountsQuery.data?.accounts;
  const scopedAccount = scopedId ? knownAccounts?.find((a) => a.id === scopedId) : undefined;
  const scopedPlatform = useAccountPlatform(scopedId) ?? (scopedAccount ? accountPlatform(scopedAccount) : null);
  const qc = useQueryClient();
  const roster = useRosterRef();
  const { filter, listId, query, limit = PAGE_SIZE, order = "recent", enabled: wanted = true } = params;
  const rosterPlatforms = useMemo(() => new Map(knownAccounts?.map((a) => [a.id, accountPlatform(a)])), [knownAccounts]);
  const platformOf = useCallback((accountId: string) =>
    scope.kind === "model" ? scopedPlatform : rosterPlatforms.get(accountId) ?? null, [scope.kind, scopedPlatform, rosterPlatforms]);
  const honours = useCallback((accountId: string | undefined) =>
    platformHonours(platformOf(accountId ?? ""), filter, listId), [platformOf, filter, listId]);
  const cellMap = useCellMap();
  const waitCells = cellMode() && !cellMap;
  const placed = useMemo(() => cellMap ? new Set(cellMap.accounts.map((a) => a.account_id)) : null, [cellMap]);
  const unknown = useUnknownAccounts();
  const readFrom = readFromIds(scope, accounts.map((a) => a.id), platformOf, filter, listId, unknown)
    .filter((id) => !placed || placed.has(id));
  const modelGroups = useModelGroups();
  const gated = readFrom.length === 0 && (scope.kind === "model" || modelGroups?.empty === true);
  const unknownAccount = scopedId !== null && unknown.has(scopedId);

  const isMember = useModelGroupMember();
  const includesChat = useCallback((row: OFChatItem) =>
    isMember(chatAccountOf(row, scopedId) ?? ""), [isMember, scopedId]);
  const eligibleFallbackRows = useCallback((rows: OFChatItem[]) => {
    const kept = rows.filter((row) => {
      const aid = chatAccountOf(row, scopedId) ?? "";
      return isMember(aid) && honours(row.__accountId) && (!placed || placed.has(aid));
    });
    return kept.length === rows.length ? rows : kept;
  }, [honours, isMember, placed, scopedId]);

  const accountKey = chatListAccountKey(scope, accounts);

  const scopeKey = ["chats", scope.kind, accountKey] as const;

  const queryKey = chatsQueryKey(scope.kind, accountKey, { filter, listId, query, limit, order, gated });

  const refreshOnceRef = useRef(false);
  const keyHash = hashKey(queryKey);
  const keyRef = useRef(keyHash);
  keyRef.current = keyHash;
  const loadMoreState = useRef(initialLoadMore(keyHash));
  const step = (a: LoadMoreAction): Pending | null => {
    const prev = loadMoreReducer(loadMoreState.current, { type: "reset", key: keyRef.current });
    loadMoreState.current = loadMoreReducer(prev, a);
    return startedBy(prev, loadMoreState.current);
  };

  const enabled =
    wanted && !waitCells && (scope.kind === "model" ? !!scope.accountId : accounts.length > 0);

  const q = useInfiniteQuery<StampedPage>({
    queryKey,
    enabled,
    initialPageParam: 0,
    // MUST mirror prefetchModelChatList's config: both share one key, and a missing getNextPageParam corrupts the query.
    getNextPageParam: (lastPage, allPages) => {
      if (!lastPage.hasMore) return undefined;
      const offset = allPages.length * limit;
      return lastPage.cellCursors ? { offset, cellCursors: lastPage.cellCursors } : offset;
    },
    queryFn: (ctx) => {
      const param = ctx.pageParam as CellPageParam;
      const offset = typeof param === "object" ? param.offset : param ?? 0;
      const state = qc.getQueryState<InfiniteData<StampedPage>>(ctx.queryKey);
      const fetchMore = !!state?.fetchMeta?.fetchMore;
      const kept = replayCachedPage(state, offset, limit, param);
      if (kept) return kept;
      const lm = loadMoreState.current;
      const pending = fetchMore && lm.key === hashKey(ctx.queryKey) ? pendingFor(lm, offset) : null;
      if (pending && pending === lm.pending) loadMoreState.current = loadMoreReducer(lm, { type: "taken", pending, offset });
      const bypass = refreshOnceRef.current && offset === 0;
      const caller = listCaller({
        fetchMore, pending: pending?.caller ?? null, refresh: refreshOnceRef.current && !fetchMore,
        cached: !!state?.data?.pages?.length, offset, query: !!query,
      });
      return fetchPage(
        scope, readFrom, offset, filter, listId, query, limit, qc,
        // Only a search may read ctx.signal: React Query cancels a fetch whose signal was read once its key loses its last observer, dropping a next page in flight.
        { roster, refresh: bypass, retryCells: refreshOnceRef.current && !fetchMore, order, signal: query ? ctx.signal : undefined, caller, intent: pending?.explicit ? "explicit" : undefined,
          priority: listPriority(caller, resyncPending(qc.getQueryCache().find({ queryKey: ctx.queryKey, exact: true }))),
          cellCursors: typeof param === "object" ? param.cellCursors : undefined, queryKey: ctx.queryKey },
      );
    },
    staleTime: chatsStaleTime,
    refetchOnWindowFocus: false,
    placeholderData: (prev, prevQuery) => {
      if (gated) return undefined;
      const prevKey = prevQuery?.queryKey;
      const prevAccountKey = String(prevKey?.[2] ?? "");
      const sameScope =
        prevKey?.[0] === scopeKey[0] &&
        prevKey[1] === scopeKey[1] &&
        (scope.kind !== "model" || accountsWithoutToken(prevAccountKey) === scope.accountId) &&
        actorOfToken(prevAccountKey) === actorOfToken(accountKey);
      const previous = sameScope && prevKey ? keepPreviousData(placeholderForView(prev, prevKey, queryKey)) : undefined;
      if (!previous) return previous;
      const pages = previous.pages.map((page) => {
        const rows = eligibleFallbackRows(page.rows);
        return rows === page.rows ? page : { ...page, rows };
      });
      if (placed && previous.pages.some((p) => p.rows.length > 0) && pages.every((p) => p.rows.length === 0)) return undefined;
      return pages.every((page, i) => page === previous.pages[i]) ? previous : { ...previous, pages };
    },
    structuralSharing: commitChatPages(qc, queryKey, shareChatPages),
  });

  const headOf = (ids: readonly string[]) => fetchPage(
    scope, ids, 0, filter, listId, query, limit, qc,
    { roster, priority: "background", order, caller: "poll", queryKey },
  );
  const fetchHead = async (): Promise<HeadUpdate> => {
    const down = cellMap ? readFrom.filter((id) => !eventBus.isConnected(id)) : [];
    if (!down.length || down.length === readFrom.length) {
      const head = await headOf(readFrom);
      return cellMap && head.partial ? spliceInto(readFrom, head, order) : (prev) => withHead(prev, head);
    }
    return spliceInto(down, await headOf(down), order);
  };
  const live = () => (cellMap ? readFrom.every((id) => eventBus.isConnected(id)) : eventBus.isConnected());

  const pollNow = useHeadPagePoll({ enabled: enabled && readFrom.length > 0, queryKey, fetchHead, live });

  const [unreadClicks, unreadClicked] = useReducer((n: number) => n + 1, 0);
  const unreadClicksDone = useRef(0);
  useEffect(() => {
    if (unreadClicksDone.current === unreadClicks || !enabled || filter !== "unread") return;
    unreadClicksDone.current = unreadClicks;
    if (listId || query || order !== "recent" || !readFrom.length) return;
    let started = false;
    for (const accountId of readFrom) {
      relay.get<{ pages?: number }>(UNREAD_REFRESH_PATH, { accountId, priority: "background" })
        .then((r) => { if ((r?.pages ?? 0) > 0) started = true; }, () => {});
    }
    const t = setTimeout(() => { if (started) pollNow.current(); }, UNREAD_CLICK_REPAINT_MS);
    return () => clearTimeout(t);
  }, [unreadClicks, enabled, keyHash]); // eslint-disable-line react-hooks/exhaustive-deps

  const rows = useMemo(() => {
    const out: OFChatItem[] = [];
    const seen = new Set<string>();
    for (const p of q.data?.pages ?? []) {
      for (const c of p.rows) {
        if (!includesChat(c) || (placed && !placed.has(c.__accountId ?? ""))) continue;
        const key = chatRowKey(c);
        if (seen.has(key)) continue;
        seen.add(key);
        out.push(c);
      }
    }
    return out;
  }, [q.data, placed, includesChat]);

  const cellQuery = cellMap && scope.kind === "all" ? qc.getQueryCache().get(keyHash) : undefined;
  const cellStatus = useInboxCellStatus(cellQuery);
  const readFromKey = readFrom.join(",");
  const { grey, loading, rereading, causes } = useMemo(() => {
    const grey = new Set(cellStatus.grey);
    if (cellQuery && q.data && !q.isPlaceholderData) {
      q.data.pages.forEach((page, index) => {
        if (!page.missing?.length) return;
        const param = q.data!.pageParams[index] as CellPageParam | undefined;
        const offset = typeof param === "object" ? param.offset : param ?? index * limit;
        const pending = cellStatus.inbox ? loadingAccounts(cellStatus.inbox, offset) : undefined;
        const clean = cellStatus.inbox ? answeredAccounts(cellStatus.inbox, offset) : undefined;
        for (const id of page.missing) if (!pending?.has(id) && !clean?.has(id) && !cellStatus.quiet.has(id)) grey.add(id);
      });
    }
    const shown = readFromKey || scope.kind === "model" ? new Set(readFromKey ? readFromKey.split(",") : []) : null;
    if (shown) for (const id of grey) if (!shown.has(id)) grey.delete(id);
    const loading = new Set([...cellStatus.loading].filter((id) => !grey.has(id) && (!shown || shown.has(id))));
    const rereading = new Set([...loading].filter((id) => cellStatus.rereading.has(id)));
    return { grey, loading, rereading, causes: waitCauses([...grey, ...loading], cellStatus.causes) };
  }, [cellQuery, cellStatus, limit, q.data, q.isPlaceholderData, readFromKey, scope.kind]);
  const fetchedLive = enabled && !q.isPlaceholderData && q.data?.pages[0]?.session === SESSION;
  const unsettled = useMemo(() => new Set(q.data?.pages.flatMap((page) => page.missing ?? [])), [q.data]);
  const failed = useMemo(() => cellMap || q.isPlaceholderData ? NO_FAILED : unsettled, [cellMap, q.isPlaceholderData, unsettled]);

  const head = q.isPlaceholderData ? undefined : q.data?.pages[0];
  const autoReadBlocked = q.isError || (!!head?.truncated && !!head.partial);

  const nextPage = (p: Pending) =>
    q.fetchNextPage({ cancelRefetch: false }).finally(() => step({ type: "taken", pending: p }));

  const loadMore = (caller: ListCaller, visibleRows?: number): Promise<unknown> => {
    const state = qc.getQueryState<InfiniteData<StampedPage>>(queryKey);
    if (state?.data?.pages[0]?.truncated && state.fetchStatus === "idle") {
      return isExplicitCaller(caller) || !autoReadBlocked ? q.refetch() : Promise.resolve();
    }
    const busy: Busy = !state || state.fetchStatus === "idle" ? "idle" : state.fetchMeta?.fetchMore ? "next" : "walk";
    const started = step({
      type: "request", caller, busy, hasMore: !!q.hasNextPage, failed: state?.status === "error",
      mayAuto: mayAutoPage({ pagesLoaded: state?.data?.pages?.length ?? 0, visibleRows: visibleRows ?? rows.length }),
    });
    if (started) return nextPage(started);
    return busy === "next" ? q.fetchNextPage({ cancelRefetch: false }) : Promise.resolve();
  };

  const settledRef = useRef<() => void>(() => {});
  settledRef.current = () => {
    const started = step({ type: "settled", ok: !q.isError, hasMore: !!q.hasNextPage });
    if (started) void nextPage(started);
  };
  useEffect(() => {
    if (!q.isFetching) settledRef.current();
  }, [q.isFetching, keyHash]);

  const refresh = useCallback(() => {
    refreshOnceRef.current = true;
    return q.refetch().finally(() => {
      refreshOnceRef.current = false;
    });
  }, [q]);

  return extendQueryResult(q, {
    keyHash,
    data: rows,
    grey,
    loading,
    rereading,
    causes,
    failed,
    readFrom,
    loadKey: keyHash,
    settled: (accountId: string | null) => !unsettled.has(accountId ?? ""),
    pages: q.data?.pages.map((p) => p.rows.filter(includesChat)),
    hasMore: !!q.hasNextPage || !!head?.truncated,
    autoReadBlocked,
    scanned: q.data?.pages.reduce((sum, p) => sum + (p.scanned ?? p.rows.length), 0) ?? 0,
    loadMore,
    isFetchingMore: q.isFetchingNextPage,
    refresh,
    fetchedLive,
    eligibleFallbackRows,
    includesChat,
    gated,
    canUseSeed: q.isPending && !gated,
    unknownAccount,
    unreadClicked,
  });
}
