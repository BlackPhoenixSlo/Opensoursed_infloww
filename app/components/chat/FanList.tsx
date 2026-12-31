"use client";

/**
 * FanList — the left rail of /inbox (formerly ChatList).
 *
 * Rows display fan avatar, name, last message preview, unread dot, and
 * (in Unified mode) a colored dot identifying the model account. The
 * dot color comes from AccountMeta.color, which Setup lets the user set.
 *
 * Click a row → notify parent with (accountId, fanId). Parent owns the
 * "which chat is selected" state because that state also drives the
 * right-pane MessageList.
 */

import { useCallback, useEffect, useMemo, useReducer, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import {
  cachedUnreadView, chatListAccountKey, chatsQueryKey, useCachedChatPages, useChatList, listPaintKey,
} from "@/hooks/useChatList";
import { useUnreadMessagesPrefetch } from "@/hooks/useUnreadMessagesPrefetch";
import { prefetchChatMessages } from "@/hooks/useChatMessages";
import { seedQueryOptions } from "@/hooks/useChatMessagesLocal";
import { prefetchChatScreen } from "@/hooks/useChatScreen";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { ofUserNameKey, useOFUserNameMap, type OFUserName } from "@/hooks/useOFUser";
import { useRecentChatsLocal } from "@/hooks/useRecentChatsLocal";
import { cellMode } from "@/lib/cellFlag";
import { downKey, useAnyDownAccounts, useCellMap, useDownAccounts, useDownCells, useStreamReconnecting } from "@/lib/cellMap";
import CellDownNote from "@/components/cells/CellDownNote";
import { perfPaintOnce } from "@/lib/perfLog";
import { afterPaint, chatWarm, useInboxCreatorOutcomes, useModelSwitchSettle, useVisibleWait } from "@/hooks/useVisibleWait";
import { onIdle } from "@/lib/idle";
import { creatorCached, creatorOutcome, modelSwitchState, type OpenStart } from "@/lib/perfSpans";
import { fromThisPage, useAccountLabel, useAccounts, usePlatformAccounts, useUngroupedPlatformAccounts } from "@/hooks/useAccounts";
import { useUnreadBadgeFreshness } from "@/hooks/useCreatorFreshness";
import { useFullAiAccounts, useHeldRosterCounts } from "@/hooks/useRosterCounts";
import type { CreatorFreshnessState } from "@/lib/creatorFreshness";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { useFanSpend } from "@/hooks/useFanSpend";
import { useFanDrawerDefault } from "@/hooks/useFanDrawerDefault";
import { useBlurMode } from "@/hooks/useBlurMode";
import { useCompactMedia } from "@/hooks/useCompactMedia";
import { useChatSortMode } from "@/hooks/useChatSortMode";
import { useDeferredMount } from "@/hooks/useDeferredMount";
import { useHeldFor } from "@/hooks/useHeldFor";
import { useStableHandler } from "@/hooks/useStableHandler";
import { useFanActivity } from "@/hooks/useLastPurchases";
import { useChatFolders } from "@/hooks/useChatFolders";
import { useAccountPlatform } from "@/hooks/useCan";
import { useModelGroups } from "@/contexts/ModelGroupContext";
import { useScope } from "@/contexts/ScopeContext";
import { useIsChatterOnly } from "@/components/shell/useIsChatterOnly";
import { MP } from "@/lib/messagesPro";
import { accountPlatform, can, platformRow, useFallbackPlatform } from "@/lib/platform";
import { ofMeQuery } from "@/lib/ofMe";
import { CHATS_PAGE } from "@/lib/screenBundle";
import { cn } from "@/lib/utils";
import { fanInboxGroup, splitInboxKey } from "@/lib/splitInbox";
import { badgeUnreadView, chatAccountOf, chatRowKey, UNREAD_VIEW_MAX_AGE_MS, type UnreadView } from "@/lib/chatsCache";
import { relayNow } from "@/lib/ageClock";
import { describeLoadError, isDeepRefused, isRateLimited, setRelayFocus, type OFChatItem } from "@/lib/relay";
import { INTENT_EVENTS, mayAutoPage, scrollGesture, type IntentEvent, type ListCaller } from "@/hooks/chatListLoadMore";
import { FAN_ROW_AVATAR_CSS_PX, proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { type FanId, lastMessageFromFan, sameUserId } from "@/lib/fanId";
import { isUnreadChat, owesReply } from "@/lib/chatUnread";
import { platformHonours } from "@/lib/chatFilters";
import { mergeOwed } from "./fanListOwe";
import { sessionConnectivity } from "@/lib/sessionConnectivity";
import { AiRepliesList } from "./AiRepliesList";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { preloadChatSurface } from "./LazyChatSurface";
import { useIdleChunkPreload } from "./idleChunkPreload";
import { useChipPrefs } from "./chipPrefs";
import { fanListChips } from "./fanListChipSet";
import { inboxListState } from "./inboxListState";
import { FanListFilters, type ActiveChip } from "./FanListFilters";
import { aiRepliesShown, fanListModeReducer, initialFanListMode } from "./fanListMode";
import { FanListHeader } from "./FanListHeader";
import { FanListEmpty, FanListSkeleton, LoadMoreConversations, ShowMoreRows } from "./FanListStates";
import { FanRow, fanNameOf } from "./FanRow";
import { orderHoldView } from "./fanListOrderHold";
import {
  initialPaging, pagingReducer, pagingView,
} from "./fanListPaging";
import { attentionCount, chipCountsWithUnreadView, sortFanRows, sortModeFor } from "./fanListSort";
import { SplitInbox } from "./SplitInbox";
import { totalSpendOf } from "./totalSpend";
import { useFanListMarkRead } from "./useFanListMarkRead";
import { useFanListOrderHold } from "./useFanListOrderHold";
import { useInboxCreators } from "@/hooks/useInboxPickGate";
import { useInboxGroup } from "./useInboxGroup";
import { inboxPicks, oweTotal, tabTotals } from "./inboxBadges";
import { badgeReady, badgeUnread, otherInboxesUnread, todaysUnread, totalsOn, type AccountsAnswer } from "./unreadBadge";
import { BRAND_NAME } from "@/lib/brand";

const NO_TOTALS: CreatorFreshnessState = {};
const ZERO_SPEND = () => 0;
export const fanListBulkBarMod = lazyModule(() => import("./FanListBulkBar"));
const preloadBulkBar = () => preloadQuietly(fanListBulkBarMod);
const folderPickerMod = lazyModule(() => import("./FolderPicker"));

/** Owe reply auto-paginates until OWE_REPLY_TARGET rows are filled or
 *  OWE_REPLY_SCAN_CAP rows have been scanned (whichever comes first). */
const OWE_REPLY_TARGET = 8;       // stop early once we have this many on screen
const OWE_REPLY_SCAN_CAP = 100;   // and never scan more than this many chats deep

// clientHeight 0 = tab hidden or panel not laid out yet: autofilling then would page forever.
function autofillDue(
  scroller: HTMLElement | null | undefined,
  a: { hasMore: boolean; fillExhausted: boolean; failed: boolean; pagesLoaded: number; visibleRows: number },
): boolean {
  if (!a.hasMore || a.fillExhausted || a.failed || !mayAutoPage(a)) return false;
  if (!scroller || scroller.offsetParent === null || scroller.clientHeight === 0) return false;
  const railRoom = parseFloat(getComputedStyle(scroller).paddingBottom) || 0;
  return scroller.scrollHeight - railRoom <= scroller.clientHeight + 80;
}

// The search box is sent as OF's `query` once typing pauses this long: each
// live search takes seconds (measured 6.8-8.3 s on a live deployment), so a name typed fast is
// one search, not one per letter. 250 ms, as the PPV fan search, the GIF and
// tag pickers and the in-thread search debounce.
export const SEARCH_DEBOUNCE_MS = 250;
export const CREATOR_UNKNOWN_LINE = "This Creator is disconnected. Reconnect it on the Creators page.";
const OWE_REPLY_EMPTY = "No read chats awaiting reply. Unread chats are under Unread.";
const OWE_REPLY_EMPTY_SO_FAR = "No read chats awaiting reply so far. Unread chats are under Unread.";

if (typeof window !== "undefined" && !(window as unknown as { __chatlistBuildLogged?: boolean }).__chatlistBuildLogged) {
  console.info("[ChatList] build chats-scroll-cap-v6 (rt-row-bubble) loaded");
  (window as unknown as { __chatlistBuildLogged?: boolean }).__chatlistBuildLogged = true;
}

export interface FanListSelection {
  accountId: string;
  fanId: FanId;
  chat: OFChatItem;
}

export function splitWaits(
  grey: Iterable<string>, loading: Iterable<string>,
  accountById: ReadonlyMap<string, { platform?: string | null; session_dead_at?: unknown }>, down: ReadonlySet<string>,
): { grey: string[]; loading: string[]; lost: string[]; cellDown: string[] } {
  const isDown = (id: string) => down.has(downKey(accountById.get(id)?.platform, id));
  const isLost = (id: string) => isDown(id) || !!accountById.get(id)?.session_dead_at;
  const lost = [...grey, ...loading].filter(isLost).sort();
  return {
    grey: [...grey].filter((id) => !isLost(id)), loading: [...loading].filter((id) => !isLost(id)),
    lost, cellDown: lost.filter(isDown),
  };
}

export function FanList({
  selected, onSelect, onPressEnd, setTabTitle = true, actions, warmWindowMs, hidden = false, sortedRowsRef,
}: {
  selected: FanListSelection | null;
  sortedRowsRef?: { current: readonly OFChatItem[] };
  hidden?: boolean;
  onSelect: (sel: FanListSelection, start?: OpenStart) => void;
  onPressEnd?: (commit: boolean) => void;
  /** When true (default) ChatList writes "(N) Inflowwww" into document.title
   *  based on the All-set attention count. Pages that want a different
   *  tab-title format (e.g. /group) opt out and set their own. */
  setTabTitle?: boolean;
  /** Rendered between the Fan List header and its filters: Messages Pro's
   *  Fan List buttons, given the Creators that have rows loaded. */
  actions?: (rowAccountIds: readonly string[]) => ReactNode;
  /** The opened Thread's prefetch window (its `prefetchWindowMs`): a row's
   *  hover or press warm-up skips a thread fetched more recently than this,
   *  so the open rides that read instead of reading again. Unset: 15 s. */
  warmWindowMs?: number;
}) {
  const { scope } = useScope();
  const activeGroupName = useModelGroups()?.active?.name ?? null;
  const accounts = usePlatformAccounts(undefined, cellMode());
  const agencyAccounts = useUngroupedPlatformAccounts();
  const creatorName = useAccountLabel(scope.kind === "model" ? scope.accountId : null);
  const qc = useQueryClient();
  const principal = usePrincipalId();
  // Settled trimmed search committed by FanListHeader once typing rests SEARCH_DEBOUNCE_MS; clearing applies at once.
  const [query, setQuery] = useState("");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [splitInboxOpen, setSplitInboxOpen] = useState(false);
  const chatterOnly = useIsChatterOnly();
  const [keepDrawerOpen, setKeepDrawerOpen] = useFanDrawerDefault();
  const [blurMode, setBlurMode] = useBlurMode();
  const [compactMedia, setCompactMedia] = useCompactMedia();
  const [storedSortMode, setSortMode] = useChatSortMode();
  const fullAiAccounts = useFullAiAccounts();
  const [chipPrefs] = useChipPrefs();
  // Folder list + activity deferred so they don't compete with /chats + enrichWithUsers on cold load.
  const foldersReady = useDeferredMount(2500);
  // Pinned chat-folders (per single account). Unified mode hides them
  // because pinning is per-account on OF's side.
  const singleAcctId = scope.kind === "model" ? scope.accountId : null;
  const [mode, dispatchMode] = useReducer(fanListModeReducer, singleAcctId ?? "all", initialFanListMode);
  if (mode.scope !== (singleAcctId ?? "all")) dispatchMode({ type: "scopeChanged", scope: singleAcctId ?? "all" });
  if (mode.aiRequested && chipPrefs.hidden.includes("ai")) dispatchMode({ type: "aiChipHidden" });
  const { chip: picked, picks } = mode;
  const aiScopeIds = useMemo(() => singleAcctId ? [singleAcctId] : accounts.map((a) => a.id), [singleAcctId, accounts]);
  const hasFullAi = useMemo(() => aiScopeIds.some((id) => fullAiAccounts.has(id)), [aiScopeIds, fullAiAccounts]);
  const aiReplies = aiRepliesShown(mode, hasFullAi);
  const shownCreators = useInboxCreators();
  const inbox = useInboxGroup(shownCreators);
  const splitTargets = useMemo(() => singleAcctId === null ? agencyAccounts.map((a) => a.id) : [singleAcctId],
    [agencyAccounts, singleAcctId]);
  const scopeRows = useCallback((rows: OFChatItem[]) =>
    inbox.inGroup ? rows.filter(inbox.inGroup) : rows, [inbox.inGroup]);
  const pinnedFolders = useChatFolders(foldersReady ? singleAcctId : null).data ?? [];
  const listCreators = useMemo(
    () => (singleAcctId ? [] : accounts.filter((a) => can(accountPlatform(a), "filter_folders"))), [singleAcctId, accounts]);
  const pickerAcctId = singleAcctId ?? listCreators[0]?.id ?? null;
  // "Unread with tips" is OF's per-Creator filter, offered only while the
  // Creator has tips on (as OF's own chats list gates it, ofMirrorChats.ts).
  const tipsEnabled = useQuery({
    ...ofMeQuery(foldersReady ? singleAcctId : null),
    select: (me) => me.tipsEnabled === true,
  }).data ?? false;
  const scopedPlatform = useAccountPlatform(singleAcctId);
  const fallback = useFallbackPlatform();
  const scopePlatforms = useMemo(() => {
    if (singleAcctId || accounts.length === 0) return [scopedPlatform ?? fallback];
    return [...new Set(accounts.map(accountPlatform))];
  }, [scopedPlatform, singleAcctId, accounts, fallback]);
  // The filter the list runs: a chip the scope hides reads as All in this render, so no request carries it.
  const { chips, active } = fanListChips({
    platforms: scopePlatforms, tipsEnabled, pinnedFolderIds: pinnedFolders.map((f) => String(f.id)), active: picked, hidden: chipPrefs.hidden,
  });
  useEffect(() => {
    if (active !== picked) dispatchMode({ type: "chipShown", chip: active });
  }, [active, picked]);

  // The list on screen; a new one gets a fresh paging budget (one action).
  // `accountKey` is useChatList's: the Creator, or in All Models the set.
  const accountKey = chatListAccountKey(scope, accounts);
  const view = pagingView({ scopeKind: scope.kind, accountKey, active, query });
  const [paging, dispatchPaging] = useReducer(pagingReducer, view, initialPaging);
  // Reset during render, not in an effect: the new list's first render must
  // not draw or page with the old list's budget. `view` is a string: settles.
  if (paging.view !== view) dispatchPaging({ type: "resetFor", view });
  const bulkBarUi = useLazyModule(fanListBulkBarMod, picks !== null);

  // Hover-prefetch for chat messages. When the pointer rests on a row
  // for ~120ms we warm its thread (`prefetchChatMessages`: useChatMessages'
  // own head page, merged over what is cached, so a paged history or a live
  // message survives it), so by the time the user actually clicks the first
  // page is already in cache and the chat opens instantly. The 120ms dwell
  // prevents brushing past 30 rows from firing 30 requests.
  //
  // Background priority is required, not cosmetic: an untagged relay.get
  // defaults to 'user' ([relay.ts:78]), so sweeping the pointer down the
  // list would spend the per-account lane's reserved user slots on rows
  // nobody opened — and the click that follows would queue behind the
  // hovers that preceded it. Only a click waits on 'user'
  // ([useChatList.ts:260-264]). A click landing mid-prefetch joins it
  // (`yieldOnOpen: false`): a hover's on the background lane, a press's on the
  // user lane (a press is the click's start, `pressRow`).
  const prefetchTimerRef = useRef<number | null>(null);
  // The selection whose row was last scrolled into view. A selection's row
  // scrolls (nearest edge) the first time it renders, then never again for
  // that selection, so the list doesn't jump on every render.
  const scrolledSelectionRef = useRef<string | null>(null);
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const PREFETCH_DWELL_MS = 120;
  const prefetchMessages = useCallback((aid: string, fid: FanId) => {
    if (!aid || !fid) return;
    void qc.prefetchQuery(seedQueryOptions(aid, fid));
    void prefetchChatMessages(qc, aid, fid, { yieldOnOpen: false, staleTime: warmWindowMs });
  }, [qc, warmWindowMs]);
  const prefetchRowNow = useCallback((aid: string, fid: FanId, trigger: "hover" | "focus") => {
    chatWarm(aid, fid, trigger);
    prefetchMessages(aid, fid);
  }, [prefetchMessages]);
  // A press is the click's start: its thread read is the user's (the click joins it, so on the background lane it
  // would wait behind the Creator's own chat list and badges), and its Creator becomes the relay queue's focus
  // (app/lib/relaySchedule.ts), so the rest of that Creator's reads never wait behind other Creators'.
  const pressRow = useCallback((aid: string, fid: FanId) => {
    if (!aid || !fid) return;
    preloadChatSurface();
    chatWarm(aid, fid, "press");
    setRelayFocus(aid);
    prefetchChatScreen(qc, aid, principal, fid);
    void prefetchChatMessages(qc, aid, fid, { yieldOnOpen: false, user: true, staleTime: warmWindowMs });
  }, [qc, principal, warmWindowMs]);
  const scheduleRowPrefetch = useCallback((aid: string, fid: FanId, trigger: "hover" | "focus") => {
    preloadChatSurface();
    if (prefetchTimerRef.current != null) window.clearTimeout(prefetchTimerRef.current);
    prefetchTimerRef.current = null;
    if (selectedRef.current?.accountId === aid && sameUserId(selectedRef.current.fanId, fid)) return;
    prefetchTimerRef.current = window.setTimeout(() => {
      prefetchTimerRef.current = null;
      prefetchRowNow(aid, fid, trigger);
    }, PREFETCH_DWELL_MS);
  }, [prefetchRowNow]);
  const cancelRowPrefetch = useCallback(() => {
    if (prefetchTimerRef.current != null) {
      window.clearTimeout(prefetchTimerRef.current);
      prefetchTimerRef.current = null;
    }
  }, []);
  // Ref for the selected row only. React calls it whenever that row mounts;
  // scrolledSelectionRef keeps it to one scroll per selection.
  // Stable (it reads the selection through a ref), so a memoized row is not
  // re-rendered for a selection that is not its own.
  const revealSelectedRow = useCallback((el: HTMLButtonElement | null) => {
    const sel = selectedRef.current;
    if (!el || !sel) return;
    const key = `${sel.accountId}:${sel.fanId}`;
    if (scrolledSelectionRef.current === key) return;
    scrolledSelectionRef.current = key;
    el.scrollIntoView({ block: "nearest" });
  }, []);
  // The parent's onSelect, made stable for the memoized rows (callers pass
  // inline arrows).
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const selectRow = useCallback((sel: FanListSelection) => onSelectRef.current(sel), []);
  const onPressEndRef = useRef(onPressEnd);
  onPressEndRef.current = onPressEnd;
  const pressSelectRow = useCallback((sel: FanListSelection) => onSelectRef.current(sel, "press"), []);
  const endPress = useCallback((commit: boolean) => onPressEndRef.current?.(commit), []);
  // Unmount cleanup: a pending prefetch timer would otherwise fire after
  // the component is gone (cheap but pointless network).
  useEffect(() => () => {
    if (prefetchTimerRef.current != null) {
      window.clearTimeout(prefetchTimerRef.current);
      prefetchTimerRef.current = null;
    }
  }, []);

  // Server-side filter to send to /chats. The standard built-ins map 1:1
  // (with "all" → null). `owe-reply` is client-side only — we still pull
  // the full list. Folder selections map to filter=null + list_id.
  const serverFilter =
    active.kind === "builtin"
      ? (active.key === "all" || active.key === "owe-reply" ? null : active.key)
      : null;
  const serverListId =
    active.kind === "folder" ? active.listId : null;

  const q = useChatList({
    enabled: !aiReplies,
    filter: serverFilter,
    listId: serverListId,
    query: query || null,
  });

  const qRef = useRef(q);
  qRef.current = q;
  const pickChip = useCallback((next: ActiveChip) => {
    if (next.kind === "builtin" && next.key === "unread") qRef.current.unreadClicked();
    dispatchMode({ type: "pickChip", chip: next });
  }, []);
  const visibleRowsRef = useRef(0);
  const loadMore = useCallback((caller: ListCaller) => qRef.current.loadMore(caller, visibleRowsRef.current), []);

  const accountById = useMemo(() => {
    const m = new Map<string, { color?: string | null; nickname?: string | null; platform?: string | null; session_dead_at?: string | null }>();
    for (const a of accounts) m.set(a.id, { color: a.color, nickname: a.nickname, platform: a.platform, session_dead_at: a.session_dead_at });
    return m;
  }, [accounts]);

  const allRows = q.data ?? [];

  // Cold-start placeholder: while the real `/chats` fetch is still in
  // flight and we have no rows yet, render the local SQLite seed
  // (sub-50ms) so the panel has clickable rows immediately. When the
  // real query lands the seed dissolves on the next render — `q.data`
  // takes over because `displayRows` reads from it first. Filter the
  // seed by accountId in single-model scope so we don't briefly flash
  // other accounts' chats. Enabled only while pending so the seed
  // query doesn't keep running once the real list is in cache.
  const seedAccountId = scope.kind === "model" ? scope.accountId : null;
  const { canUseSeed, eligibleFallbackRows } = q;
  // Owe-reply uses the relay's amber rule (`owesReply`) so the chip and the Creator tab agree.
  const oweReplyActive = active.kind === "builtin" && active.key === "owe-reply";
  const seedQ = useRecentChatsLocal({
    enabled: !aiReplies && canUseSeed && !oweReplyActive,
    accountId: seedAccountId,
  });
  const oldestAllowed = oweReplyActive || (active.kind === "builtin" && active.key === "unread");
  const sortMode = sortModeFor(storedSortMode, oldestAllowed);
  // The row's owe dot belongs to the Owe reply extra (ADR-0003; spec, Rows):
  // it shows only while that filter is on.
  const showOweDots = oweReplyActive;
  const isUnresponded = useCallback((c: OFChatItem) => owesReply(c, chatAccountOf(c, singleAcctId) ?? ""), [singleAcctId]);
  const owedQ = useRecentChatsLocal({
    enabled: !aiReplies && oweReplyActive && !query,
    owed: true,
    limit: OWE_REPLY_SCAN_CAP,
    accountId: seedAccountId,
  });
  const chipRows = useMemo(() => {
    if (!oweReplyActive) return allRows;
    const accountOf = (c: OFChatItem) => chatAccountOf(c, singleAcctId) ?? "";
    const dbOwed = query ? [] : eligibleFallbackRows(owedQ.rows);
    return mergeOwed(allRows, dbOwed, isUnresponded, accountOf);
  }, [allRows, oweReplyActive, query, eligibleFallbackRows, owedQ.rows, isUnresponded, singleAcctId]);
  // The Split Inbox group ANDs with the chip or folder and the search.
  const rows = useMemo(
    () => scopeRows(chipRows),
    [chipRows, scopeRows],
  );
  // Owe reply and a group narrow the loaded rows client-side, so each pages
  // on until OWE_REPLY_TARGET rows match, OWE_REPLY_SCAN_CAP rows are
  // scanned, the remaining Creators are exhausted, or automatic reads are blocked.
  const fillActive = oweReplyActive || inbox.inGroup != null;
  const scanCapped = q.scanned >= OWE_REPLY_SCAN_CAP ||
    (q.pages?.length ?? 0) >= Math.ceil(OWE_REPLY_SCAN_CAP / CHATS_PAGE);
  const liveOwed = useMemo(() => {
    if (!oweReplyActive) return rows.length;
    const live = new Set(allRows);
    return rows.filter((c) => live.has(c)).length;
  }, [oweReplyActive, allRows, rows]);
  const fillDone = !fillActive || liveOwed >= OWE_REPLY_TARGET || scanCapped || !q.hasMore || q.autoReadBlocked;
  // The fill has finished its bounded walk: no other loader pages past it.
  const fillExhausted = fillActive && fillDone;
  // A group still filling is not an empty group.
  const groupFilling = inbox.inGroup != null && !fillDone;

  // True only when we're rendering local-DB seed in place of real data.
  // Used to (a) display seed rows in the list, and (b) prevent Work
  // Unit B's autofill effect from terminating against the seed's
  // visual overflow — otherwise loadMore would never fire even when
  // the real list is empty and `hasMore` is true.
  const seedRows = useMemo(() => q.eligibleFallbackRows(seedQ.rows), [q.eligibleFallbackRows, seedQ.rows]);
  const isFromSeed = !oweReplyActive && canUseSeed && allRows.length === 0 && seedRows.length > 0;
  const displayRows: OFChatItem[] = useMemo(
    () => (isFromSeed ? scopeRows(seedRows) : rows),
    [isFromSeed, rows, seedRows, scopeRows],
  );
  const oweReplyMatches = oweReplyActive ? displayRows.length : 0;
  const shownFromDb = isFromSeed || (oweReplyActive && liveOwed === 0);

  // The rail on screen. Paint attribution is keyed by it.
  const listKey = listPaintKey(scope, serverFilter, serverListId, query || null);

  // `painted` — the first commit with clickable rows in the rail, seed or
  // real. Pairs with the `requested` that fetchPage logged for page 0, so
  // the log finally carries the number the user experiences instead of only
  // OF's round-trip. `fromSeed` keeps the two populations separable.
  useEffect(() => {
    if (displayRows.length === 0) return;
    perfPaintOnce(listKey, "chat.list", {
      count: displayRows.length,
      fromSeed: shownFromDb,
    });
  }, [displayRows, shownFromDb, listKey, q.dataUpdatedAt]);

  // Chip counts — derived from already-cached data, zero new fetches. The
  // All and Unread lists' entries are subscribed to (useCachedChatPages): a
  // live patch of them re-counts whatever chip is active (a folder, Owe).
  const allFilterKey = useMemo(
    () => chatsQueryKey(scope.kind, accountKey, { query: query || null }),
    [scope.kind, accountKey, query],
  );
  const allCached = useCachedChatPages(allFilterKey);
  const allChipBase = useMemo<OFChatItem[]>(() => {
    // When the All filter is the active query, the live rows ARE the all set.
    if (active.kind === "builtin" && active.key === "all") return allRows;
    if (!allCached?.pages) return [];
    const out: OFChatItem[] = [];
    const seen = new Set<string>();
    for (const p of allCached.pages) for (const c of p.rows) {
      if (!q.includesChat(c)) continue;
      const k = chatRowKey(c);
      if (seen.has(k)) continue;
      seen.add(k);
      out.push(c);
    }
    return out;
  }, [active, allRows, allCached, q.includesChat]);
  // The active chip's count is All's rule over the chip's own rows.
  const activeCount = useMemo(
    () => attentionCount(rows, isUnresponded),
    [rows, isUnresponded],
  );
  // The Unread chip's own list, once it is the whole truth (read from OF in
  // this page load, no page left, no Creator missing): a chat read elsewhere
  // (OF itself, another chatter, an automation) leaves it, while the All set
  // can keep it unread (the relay's cached window; frozen while Unread shows).
  // Remembered for this scope on the other chips (its cache entry outlives the
  // chip; live patches and read flips keep it current) while young; none under
  // a search. Only the Unread badge follows it: All's cache is never rewritten
  // from it (a relay-cached Unread page could hide a chat that is still unread).
  const unreadFilterKey = useMemo(
    () => chatsQueryKey(scope.kind, accountKey, { filter: "unread" }),
    [scope.kind, accountKey],
  );
  // Off the Unread chip nothing re-reads that list: its view counts only while
  // young (badgeUnreadView); `viewExpired` re-renders when it ages out.
  const onUnreadChip = active.kind === "builtin" && active.key === "unread";
  const [viewExpired, expireView] = useReducer((n: number) => n + 1, 0);
  // `unreadCached` and `allRows` only cue the re-read: the Unread entry changed (on any chip), or the live
  // list did (re-checking the view's age).
  const unreadCached = useCachedChatPages(unreadFilterKey);
  const unreadView = useMemo<UnreadView | null>(
    () => (query ? null : badgeUnreadView(cachedUnreadView(qc, unreadFilterKey), onUnreadChip, relayNow())),
    [query, unreadCached, allRows, qc, unreadFilterKey, onUnreadChip, viewExpired], // eslint-disable-line react-hooks/exhaustive-deps
  );
  useEffect(() => {
    if (!unreadView || onUnreadChip) return;
    const t = setTimeout(expireView, Math.max(0, unreadView.asOf + UNREAD_VIEW_MAX_AGE_MS - relayNow()));
    return () => clearTimeout(t);
  }, [unreadView, onUnreadChip]);
  const groupChipBase = useMemo(
    () => scopeRows(allChipBase),
    [allChipBase, scopeRows],
  );
  const groupUnreadView = useMemo(
    () => unreadView && { ...unreadView, rows: scopeRows(unreadView.rows.filter(q.includesChat)) },
    [unreadView, q.includesChat, scopeRows],
  );
  const { allCount, oweReplyCount } = useMemo(
    () => chipCountsWithUnreadView(groupChipBase, groupUnreadView, { isOwed: isUnresponded }),
    [groupChipBase, groupUnreadView, isUnresponded],
  );
  // The Unread badge (unreadBadge.ts): each shown Creator's held Unread total, today's rule for the rest; under a
  // search today's rule; no number until the network accounts answer when the accounts copy says totals are on or
  // nothing is known yet (a fresh session).
  const accountsQ = useAccounts();
  const freshness = useUnreadBadgeFreshness();
  const accountsAnswer: AccountsAnswer = accountsQ.isError ? "error"
    : fromThisPage(accountsQ.dataUpdatedAt) ? "network" : "none";
  const badgeIsReady = badgeReady(totalsOn(accountsQ.data?.accounts), accountsAnswer, Object.keys(freshness).length > 0);
  // A persisted copy still fresh (inside its staleTime) is not refetched on mount: ask the network answer once.
  const { refetch: refetchAccounts, isFetching: accountsFetching } = accountsQ;
  const holdsCopyOnly = accountsAnswer === "none" && !!accountsQ.data;
  useEffect(() => {
    if (!badgeIsReady && holdsCopyOnly && !accountsFetching) void refetchAccounts({ cancelRefetch: false });
  }, [badgeIsReady, holdsCopyOnly, accountsFetching, refetchAccounts]);
  const unreadBadge = useMemo(() => {
    const accountOf = (c: OFChatItem) => chatAccountOf(c, singleAcctId) ?? "";
    const fallback = (creators: ReadonlySet<string> | null) =>
      todaysUnread(groupChipBase, groupUnreadView, { isOwed: isUnresponded }, creators, accountOf);
    // A Creator's held unread_total counts the whole inbox, not the picked group.
    const totals = inbox.inGroup ? NO_TOTALS : freshness;
    return badgeUnread(totals, shownCreators, fallback, { ready: badgeIsReady, search: !!query, rereading: q.rereading });
  }, [freshness, shownCreators, groupChipBase, groupUnreadView, isUnresponded, singleAcctId, badgeIsReady, query, inbox.inGroup,
    q.rereading]);
  const unreadCount = unreadBadge.n;
  const inboxPick = useMemo(() => inboxPicks(inbox.models), [inbox.models]);
  const roster = useHeldRosterCounts();
  const oweUnsettled = roster.pending || inbox.pending.size > 0;
  const oweChipCount = useMemo(() => {
    if (query) return oweReplyActive ? oweReplyMatches : oweReplyCount;
    if (oweUnsettled) return null;
    const loaded = oweReplyActive ? displayRows : groupChipBase;
    return oweTotal(shownCreators, inboxPick, (aid) => freshness[aid]?.values.unread_total, roster.counts,
      (creators) => loaded.filter((c) => creators.has(chatAccountOf(c, singleAcctId) ?? "") && isUnresponded(c)).length);
  }, [query, oweReplyActive, oweReplyMatches, oweReplyCount, oweUnsettled, displayRows, groupChipBase, shownCreators, inboxPick,
    freshness, roster.counts, singleAcctId, isUnresponded]);
  const tabWhole = q.fetchedLive && !q.hasMore;
  const tabCounts = useMemo(() => {
    if (query || oweUnsettled) return undefined;
    return tabTotals(shownCreators, inboxPick, roster.counts, active.kind === "builtin" ? active.key : null, tabWhole,
      (creators) => attentionCount(
        creators ? rows.filter((c) => creators.has(chatAccountOf(c, singleAcctId) ?? "")) : rows, isUnresponded),
      (aid, tab) => platformHonours(accountPlatform(accountById.get(aid) ?? {}), tab, null));
  }, [query, oweUnsettled, active, shownCreators, inboxPick, roster.counts, tabWhole, rows, singleAcctId, isUnresponded, accountById]);
  const elsewhereUnread = useMemo(() => {
    if (!inbox.inGroup) return 0;
    const whole = badgeUnread(freshness, shownCreators, () => 0, { ready: badgeIsReady, search: false, rereading: q.rereading });
    return whole.fallback.length ? 0 : otherInboxesUnread(whole.n, unreadCount);
  }, [inbox.inGroup, freshness, shownCreators, badgeIsReady, q.rereading, unreadCount]);
  // Its "as of" (dataAge `badgeAge`): only the Creators counted from a held total, none under a search or before a
  // number; a Dead-session Creator is left out.
  const deadCreators = useMemo(
    () => new Set((accountsQ.data?.accounts ?? []).filter((a) => sessionConnectivity(a)?.dead).map((a) => a.id)),
    [accountsQ.data],
  );

  const inboxTabTitle = allCount > 0
    ? `(${allCount}) Inbox · ${BRAND_NAME}`
    : `Inbox · ${BRAND_NAME}`;
  useDocumentTitle(inboxTabTitle, setTabTitle);

  const [firstWalkSettled, setFirstWalkSettled] = useState(false);
  const spendReady = foldersReady || firstWalkSettled;
  const { spend: spendMap, loaded } = useFanSpend(spendReady ? rows : []);
  const spendLoaded = spendReady && loaded;
  // Memoized so a new row order with the same account set does not re-trigger useQueries.
  const purchaseAccountIds = useMemo(() => {
    if (!foldersReady) return [];
    const set = new Set<string>();
    for (const r of rows) if (r.__accountId) set.add(r.__accountId);
    return Array.from(set).sort();
  }, [rows, foldersReady]);
  const activity = useFanActivity(purchaseAccountIds);
  const activityLoaded = foldersReady && activity.loaded;
  const lastPurchaseMap = activity.lastPurchase;
  const recentSpendMap = activity.recentSpend;

  // Apply sort mode (`sortFanRows`). We sort the *display* set rather than
  // the raw paginated `rows` so chip counts and pagination math stay anchored
  // to the canonical OF order; only visual placement reflects the user's choice.
  // A Fan with no spend-batch entry is unknown to the row, but the sort
  // still ranks them by their ledger sum, as it did before; otherwise an
  // unknown spend sorts with the zeros.
  const spendForRow = useCallback((c: OFChatItem) => {
    const key = chatRowKey(c);
    return totalSpendOf(spendMap.get(key), recentSpendMap.get(key)) ?? recentSpendMap.get(key) ?? 0;
  }, [spendMap, recentSpendMap]);
  const spendSortDep = sortMode === "recent" || sortMode === "oldest" ? null : spendForRow;
  const sortedDisplayRows = useMemo<OFChatItem[]>(
    () => sortFanRows(displayRows, sortMode, { spendOf: spendSortDep ?? ZERO_SPEND, isOwed: isUnresponded }),
    [displayRows, sortMode, spendSortDep, isUnresponded],
  );
  const inboxPickKey = inbox.models.map((m) => `${m.accountId}:${m.pick ?? ""}`).join(",");
  const holdView = orderHoldView({ pagingView: view, sortMode, aiReplies, hidden, inboxPickKey });
  const rowKey = useCallback(
    (c: OFChatItem) => `${chatAccountOf(c, singleAcctId) ?? ""}:${c.withUser.id}`,
    [singleAcctId],
  );
  const { shownRows, onPointerMove, onPointerLeave, onPointerDown } = useFanListOrderHold(sortedDisplayRows, holdView, rowKey);

  // Per-fan profile cache, keyed "<accountId>:<fanId>". `enrichWithUsers`
  // writes each fan's {name, username, avatar, customNickname} to
  // ["of-user", aid, fid]; one cache listener reads them all, without
  // triggering fetches. The chats cache only carries the slim ids/lastMessage
  // shape — names come from this side cache, so refetches / SSE patches on the
  // chats cache can't make the row revert to "fan {id}". It covers every Fan
  // (the Split Inbox dialog names Fans outside the chip's or group's rows).
  // The name key holds the presence a full read leaves there (`lastSeen`,
  // `useOFUser.ts` NAME_FIELDS) for the online rule. An unchanged Fan keeps
  // the same object, so only the rows whose name key changed re-render.
  const profileMap = useOFUserNameMap();
  // Every loaded Fan, for the Split Inbox dialog's reassign list, named as their rows are.
  const splitFans = useMemo(() => (
    splitInboxOpen
      ? (q.data ?? []).map((c) => ({
          id: c.withUser.id, name: fanNameOf(c, profileMap.get(chatRowKey(c))), accountId: chatAccountOf(c, singleAcctId),
        }))
      : []
  ), [splitInboxOpen, q.data, profileMap, singleAcctId]);

  const rowAccountSig = useMemo(() => {
    const set = new Set<string>();
    for (const r of shownRows) {
      const aid = chatAccountOf(r, singleAcctId);
      if (aid) set.add(aid);
    }
    return Array.from(set).sort().join(",");
  }, [shownRows, singleAcctId]);
  const rowAccountIds = useMemo(() => (rowAccountSig ? rowAccountSig.split(",") : []), [rowAccountSig]);
  visibleRowsRef.current = sortedDisplayRows.length;
  // Warm the top unread threads in the live sort order, not a held one. A spend sort re-orders as spend and activity land: warm the
  // order once both have landed, not each step on the way (a refetch does not
  // hold it again; new Fans' spend does).
  const sortLoaded = sortMode === "recent" || sortMode === "oldest" || (spendLoaded && activityLoaded);
  const prefetchRows = sortedDisplayRows.filter((row) => q.settled(chatAccountOf(row, singleAcctId)));
  useUnreadMessagesPrefetch(prefetchRows, !hidden && !aiReplies && q.fetchedLive && sortLoaded);
  useEffect(() => { if (sortedRowsRef && !aiReplies) sortedRowsRef.current = shownRows; });
  // The rows drawn: the first `renderCap` (ROW_RENDER_STEP).
  const renderedRows = shownRows.length > paging.renderCap ? shownRows.slice(0, paging.renderCap) : shownRows;
  useIdleChunkPreload(renderedRows.length > 0);
  const folderPicker = useLazyModule(folderPickerMod, pickerOpen);
  const hiddenRows = shownRows.length - renderedRows.length;
  const hiddenRowsRef = useRef(hiddenRows);
  hiddenRowsRef.current = hiddenRows;
  // The picks still on screen: a pick that left the list is not acted on.
  const pickedRows = useMemo(
    () => (picks ? shownRows.filter((c) => picks.has(chatRowKey(c))) : []),
    [picks, shownRows],
  );

  // "Mark all as read" acts on the chosen group's loaded chats, or on every
  // loaded chat in "All inboxes" (rung 4; NEEDS HUMAN in ticket 103).
  const markable = scopeRows(allRows);

  const refreshInbox = useStableHandler(() => {
    const targets =
      scope.kind === "model" ? [scope.accountId] : accounts.map((a) => a.id);
    for (const aid of targets) {
      qc.removeQueries({ queryKey: ["vault-media", aid] });
      qc.removeQueries({ queryKey: ["vault-lists", aid] });
      qc.removeQueries({ queryKey: ["wall-media", aid] });
      void qc.invalidateQueries({ queryKey: splitInboxKey(aid), exact: true });
    }
    // Use `refresh()` (not `refetch()`) so the next /chats
    // call carries `?refresh=1` and bypasses the Stage C
    // backend `list_chats` cache. Without this, a recently-
    // cached inbox would survive the button press. Then the Creator tab badge
    // and sidebar unread count re-read, so they follow the refreshed list.
    void q.refresh().then(() => qc.invalidateQueries({ queryKey: ["roster-counts"] }));
  });

  // The Creator whose every unread chat is loaded: one Creator in scope, no
  // group, search or list narrowing the rows, the All or Unread filter, and
  // no page left. Marking all of them is then OF's one "mark every chat
  // read" write instead of one write per chat.
  const wholeCreator =
    scope.kind === "model" && inbox.wholeInbox && !query && !serverListId &&
    (serverFilter === null || serverFilter === "unread") && !q.hasMore
      ? scope.accountId
      : null;

  const { markChatsRead, markAllRead, markingAll } = useFanListMarkRead({ markable, wholeCreator });
  const onMarkAllRead = useStableHandler(markAllRead);
  const openSplitInbox = useCallback(() => setSplitInboxOpen(true), []);
  const startSelect = useCallback(() => dispatchMode({ type: "selectStart" }), []);
  const toggleAi = useCallback(() => dispatchMode({ type: "toggleAi" }), []);
  const openFolderPicker = useCallback(() => setPickerOpen(true), []);

  // Pre-warm the SW image cache for the top rows so the OF signed-URL
  // refresh round-trip happens once per fan-session rather than each time
  // a row's <img> mounts. `Image()` rides the browser's image pipeline,
  // which the same-origin SW intercepts → cached for later mounts/popouts.
  // Ref-deduped so a re-sort never re-fires the same URL.
  const preWarmedRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (typeof window === "undefined" || hidden || sortedDisplayRows.length === 0) return;
    let cancelIdle: (() => void) | null = null;
    const cancelPaint = afterPaint(() => {
      cancelIdle = onIdle(() => {
        for (const c of sortedDisplayRows.slice(0, 30)) {
          const aid = c.__accountId ?? null;
          if (!aid) continue;
          const cached = qc.getQueryData<OFUserName | null>(ofUserNameKey(aid, c.withUser.id));
          const raw = c.withUser.avatar || cached?.avatar || null;
          if (!raw) continue;
          const url = proxyImage(raw, aid, null, thumbWidth(FAN_ROW_AVATAR_CSS_PX), "cover");
          if (!url || preWarmedRef.current.has(url)) continue;
          preWarmedRef.current.add(url);
          const img = new Image();
          img.src = url;
        }
      }, 1_500);
    });
    return () => {
      cancelPaint();
      cancelIdle?.();
    };
  }, [sortedDisplayRows, qc, hidden]);

  // Owe-reply and a Split Inbox group: keep loading more pages until we
  // either fill the target (5–8 filtered rows on screen) or scan-cap hits
  // (100 raw rows). OF has no native "fan sent last" or group filter, so we
  // have to walk the chat list ourselves; the cap keeps that walk bounded.
  const oweReplyScanned = oweReplyActive ? q.scanned : 0;
  useEffect(() => {
    if (aiReplies || fillDone) return;
    if (q.isFetching) return;
    loadMore("fill");
  }, [aiReplies, fillDone, rows.length, q.scanned, q.isFetching, loadMore]);

  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const { userScrolled } = paging;
  useEffect(() => {
    const el = sentinelRef.current;
    const root = el?.parentElement;
    if (!root) return;
    const fresh = scrollGesture();
    const onIntent = (e: Event) => {
      if (fresh(e as IntentEvent, performance.now())) dispatchPaging({ type: "scrolled" });
    };
    for (const k of INTENT_EVENTS) root.addEventListener(k, onIntent, { passive: true });
    return () => { for (const k of INTENT_EVENTS) root.removeEventListener(k, onIntent); };
  }, []);
  useEffect(() => {
    const el = sentinelRef.current;
    if (!el) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return;
        if (!qRef.current.hasMore || qRef.current.isFetching) return;
        // Loaded rows still wait behind "Show N more": no page past them.
        if (hiddenRowsRef.current > 0) return;
        // Owe-reply and a group have their own bounded walk and intentionally
        // pre-scan without waiting for user scroll, as a search does, within
        // the automatic page budget. One scroll buys one page past it.
        if (fillExhausted) return;
        if (userScrolled) {
          dispatchPaging({ type: "scrollUsed" });
          loadMore("scroll");
        } else if (fillActive) loadMore("fill");
        else if (query) loadMore("search");
      },
      // A user scroll asks for the next page one viewport before the end, so it
      // has usually landed when the chatter gets there. Fill and search need
      // the sentinel actually on screen: their pages come without a scroll.
      { root: el.parentElement, rootMargin: userScrolled ? `0px 0px ${el.parentElement?.clientHeight ?? 0}px 0px` : "0px 0px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [aiReplies, loadMore, fillExhausted, fillActive, userScrolled, query, q.isFetching]);

  // Gated on `q.isSuccess && !isFromSeed`: while the cold-start seed is
  // visible, the scroller may already overflow with placeholder rows
  // which would falsely terminate the autofill check, OR — worse — the
  // real query could land with hasMore=true and 0 real rows and we'd
  // loop loadMore against an empty result. Re-runs once seed dissolves.
  const pagesLoaded = q.pages?.length ?? 0;
  const loadMoreRef = useRef(loadMore);
  loadMoreRef.current = loadMore;
  const needAutofillCheck = q.isSuccess && !isFromSeed && !q.isFetching;
  const needSettleCheck = !firstWalkSettled && q.fetchedLive && !q.isFetching && rows.length > 0 && q.loading.size === 0 && fillDone;
  useEffect(() => {
    if (aiReplies || (!needAutofillCheck && !needSettleCheck)) return;
    const scroller = sentinelRef.current?.parentElement;
    const id = requestAnimationFrame(() => {
      const due = autofillDue(scroller, {
        hasMore: q.hasMore, fillExhausted, failed: q.autoReadBlocked, pagesLoaded, visibleRows: visibleRowsRef.current,
      });
      if (needAutofillCheck && due) loadMoreRef.current("autofill");
      else if (needSettleCheck && !due) setFirstWalkSettled(true);
    });
    return () => cancelAnimationFrame(id);
  }, [aiReplies, needAutofillCheck, needSettleCheck, rows.length, q.hasMore, q.autoReadBlocked, fillExhausted, pagesLoaded]);

  // The rows' time column is measured from this render, to the minute: the
  // column and the badges read no finer, and a clock that moved every render
  // would re-render every memoized row on every render.
  const now = Math.floor(Date.now() / 60_000) * 60_000;
  // All Models: one {color, name} per Creator, the same object every render.
  const accountChips = useMemo(() => {
    const m = new Map<string, { color: string; name: string }>();
    for (const [id, acc] of accountById) m.set(id, { color: acc.color || "#666", name: acc.nickname || id });
    return m;
  }, [accountById]);
  const { grey, loading } = q;
  const down = useDownAccounts();
  const anyDown = useAnyDownAccounts();
  const { grey: greyIds, loading: loadingIds, lost: lostIds, cellDown: cellDownIds } =
    useMemo(() => splitWaits(grey, loading, accountById, down), [grey, loading, down, accountById]);
  const cellDownSet = useMemo(() => new Set(cellDownIds), [cellDownIds]);
  const [greyCreators, loadingCreators] = useMemo(() => [greyIds, loadingIds].map((ids) => ids
    .map((id) => accountChips.get(id)?.name ?? id).sort()), [greyIds, loadingIds, accountChips]);
  const { causes, failed } = q;
  const downCells = useDownCells();
  const cellMap = useCellMap();
  const firstFetching = q.isFetching && !q.isFetchingMore;
  const readFromKey = q.readFrom.join(",");
  const downShown = useMemo(() => {
    if (!cellMode()) return [];
    const shown = new Set(readFromKey ? readFromKey.split(",") : []);
    return downCells.flatMap((d) => d.accounts.map((a) => a.account_id)).filter((id) => shown.has(id)).sort();
  }, [downCells, readFromKey]);
  const streamHeld = useStreamReconnecting();
  const reconnectingCreators = useMemo(() => (readFromKey ? readFromKey.split(",") : [])
    .filter((id) => streamHeld.has(id))
    .map((id) => accountChips.get(id)?.name ?? id).sort(), [readFromKey, streamHeld, accountChips]);
  const views = useMemo(() => {
    const shown = new Set(displayRows.map((c) => chatAccountOf(c, singleAcctId) ?? ""));
    const settling = firstFetching || !q.isFetched;
    const live = q.fetchedLive && !isFromSeed;
    return (readFromKey ? readFromKey.split(",") : []).map((id) => ({
      id, down: down.has(downKey(accountById.get(id)?.platform, id)), grey: grey.has(id) || failed.has(id), loading: loading.has(id),
      settling, hasRows: shown.has(id), live,
    }));
  }, [displayRows, singleAcctId, firstFetching, q.isFetched, q.fetchedLive, isFromSeed, readFromKey, down, accountById, grey, failed, loading]);
  const waits = useMemo(() => ({
    loading: loadingIds, down: downShown, cached: views.filter(creatorCached).map((v) => v.id).sort(), causes,
  }), [loadingIds, downShown, views, causes]);
  const greyOwner = useVisibleWait(useMemo(() => hidden ? null : [...greyIds, ...loadingIds].sort(), [hidden, greyIds, loadingIds]), lostIds, waits);
  const creators = useMemo(() => {
    if (hidden || views.length === 0) return null;
    const cellOf = new Map(cellMap?.accounts.map((a) => [a.account_id, a.cell]));
    return views.map((v) => ({ accountId: v.id, cell: cellOf.get(v.id), outcome: creatorOutcome(v) }));
  }, [hidden, views, cellMap]);
  useInboxCreatorOutcomes(q.loadKey, creators, firstFetching);
  const togglePick = useCallback((c: OFChatItem) => dispatchMode({ type: "togglePick", key: chatRowKey(c) }), []);

  // Rows stay on screen: a refused deep page or a busy OnlyFans is a line under them, not the error banner.
  const scopePlatform = scopePlatforms.length === 1 ? scopePlatforms[0] : null;
  // A no-data refetch resets isError and error, so the last settled outcome decides or each retry flickers back to the skeleton.
  const readFailed = q.errorUpdatedAt > q.dataUpdatedAt;
  const [last, setLast] = useState<{ key: string; error: Error | null }>({ key: "", error: null });
  if (q.error && (q.error !== last.error || q.keyHash !== last.key)) setLast({ key: q.keyHash, error: q.error });
  const loadError = q.error ?? (readFailed && last.key === q.keyHash ? last.error : null);
  const softError = readFailed && rows.length > 0 && (isDeepRefused(loadError) || isRateLimited(loadError));
  const errorHeld = useHeldFor(readFailed && !softError, 2000);
  const scopeDown = views.length > 0 && views.every((v) => v.down || anyDown.has(downKey(accountById.get(v.id)?.platform, v.id)));
  const groupsFailHeld = useHeldFor(inbox.failed.size > 0, 2000);
  const listState = inboxListState({
    rows: renderedRows.length, readFailed, errorHeld, groupsFailHeld, unknownAccount: q.unknownAccount, gated: q.gated,
    fetched: q.isFetched, fetching: q.isFetching, fetchedLive: q.fetchedLive, fromSeed: isFromSeed,
    groupFilling, groupsFailed: inbox.failed.size, groupsPending: inbox.pending.size,
    waits: { grey: greyCreators.length, loading: loadingCreators.length, cellDown: cellDownIds.length },
  });
  // "Load more conversations" ends the list while more chats exist and
  // nothing is loading: one click, one page, past the automatic budget too.
  // Owe reply keeps its own scan line.
  const loadMoreClick =
    oweReplyActive || q.isFetchingMore || (q.isFetching && (rows.length > 0 || listState === "skeleton")) || !q.hasMore
      ? null
      : () => void loadMore("loadmore");
  useModelSwitchSettle(
    singleAcctId, singleAcctId ? modelSwitchState(singleAcctId, renderedRows.map((c) => c.__accountId), listState, q.isError) : "loading",
    hidden, q.error as Error | null,
  );

  return (
    <div className="flex flex-col h-full min-h-0 bg-[var(--inf-pane,var(--color-panel))]">
      <div>
        <FanListHeader
          title={scope.kind === "all" ? (activeGroupName ?? "All Models") : creatorName}
          creatorId={singleAcctId}
          scopePlatforms={scopePlatforms}
          accounts={accounts}
          query={query}
          debounceMs={SEARCH_DEBOUNCE_MS}
          onQueryChange={setQuery}
        />
        {actions?.(rowAccountIds)}
        <FanListFilters
          showInboxSelector={shownCreators.length > 0 || (!chatterOnly && splitTargets.length > 0)}
          groupCount={inbox.groupCount}
          group={inbox.group}
          groupCustom={inbox.custom}
          groupLocked={inbox.locked}
          onGroupChange={inbox.setGroup}
          inboxModels={shownCreators.length > 1
            && (inbox.groupCount > 1 || inbox.models.some((m) => m.failed && m.pick != null))
            ? inbox.models.map((m) => ({ ...m, name: accountById.get(m.accountId)?.nickname || m.accountId }))
            : null}
          onModelGroupChange={inbox.setModelGroup}
          onOpenSplitInbox={chatterOnly ? null : openSplitInbox}
          fetching={q.isFetching}
          onRefresh={refreshInbox}
          markingAll={markingAll}
          hasUnread={markable.some(isUnreadChat)}
          onMarkAllRead={onMarkAllRead}
          keepDrawerOpen={keepDrawerOpen}
          onKeepDrawerOpenChange={setKeepDrawerOpen}
          blurMode={blurMode}
          onBlurModeChange={setBlurMode}
          compactMedia={compactMedia}
          onCompactMediaChange={setCompactMedia}
          onSelectChats={startSelect}
          onPreloadSelectChats={preloadBulkBar}
          sortMode={sortMode}
          oldestAllowed={oldestAllowed}
          onSortModeChange={setSortMode}
          active={active}
          onActiveChange={pickChip}
          unreadCount={unreadCount ?? 0}
          unreadAgeSources={unreadBadge.fromTotal}
          deadCreators={deadCreators}
          activeCount={activeCount}
          tabCounts={tabCounts}
          oweReplyCount={oweChipCount ?? 0}
          elsewhereUnread={elsewhereUnread}
          pinnedFolders={pinnedFolders}
          chips={chips}
          showAiReplies={hasFullAi}
          aiRepliesActive={aiReplies}
          onToggleAiReplies={toggleAi}
          onOpenFolderPicker={openFolderPicker}
        />
        {!aiReplies && picks && bulkBarUi && (
          <bulkBarUi.FanListBulkBar
            picked={pickedRows}
            shownCount={shownRows.length}
            listsAccountId={scopePlatforms.some((p) => can(p, "filter_folders")) ? singleAcctId : null}
            onSelectAll={() => dispatchMode({ type: "setPicks", keys: shownRows.map(chatRowKey) })}
            onPickOnly={(rows) => dispatchMode({ type: "setPicks", keys: rows.map(chatRowKey) })}
            onDone={() => dispatchMode({ type: "selectDone" })}
            markChatsRead={markChatsRead}
          />
        )}
      </div>
      {splitTargets.length > 0 && (
        <SplitInbox
          accountIds={splitTargets} scope={scope.kind} open={splitInboxOpen} onClose={() => setSplitInboxOpen(false)} fans={splitFans}
        />
      )}
      {pickerOpen && folderPicker && (
        <folderPicker.FolderPicker
          key={singleAcctId ?? "all"}
          accountId={pickerAcctId}
          creators={listCreators}
          chips={chips}
          ai={hasFullAi}
          onClose={() => setPickerOpen(false)}
        />
      )}

      <div
        hidden={aiReplies}
        onPointerMove={onPointerMove}
        onPointerLeave={onPointerLeave}
        onPointerDown={onPointerDown}
        className={cn(
          "flex-1 min-h-0 overflow-y-auto overscroll-y-contain transition-opacity pb-(--rail-h) scroll-pb-(--rail-h)",
          aiReplies && "hidden",
          q.isFetching && q.isPlaceholderData && "opacity-60",
        )}
      >
        {errorHeld && !scopeDown && (
          <div className="p-4 text-xs text-warn">
            {describeLoadError(loadError, { platform: scopePlatform })}
          </div>
        )}
        {groupsFailHeld && (
          <p role="alert" className="p-4 text-xs text-warn">Could not load inbox groups for {inbox.failed.size} {inbox.failed.size === 1 ? "model" : "models"}.</p>
        )}
        <CellDownNote className="mx-4 my-2" />
        {greyCreators.length > 0 && (
          <p role="status" data-cells-partial className="px-4 py-2 text-xs text-warn">
            Not loaded right now: {greyCreators.join(", ")}. Their chats may be out of date.
          </p>
        )}
        {reconnectingCreators.length > 0 && (
          <p role="status" data-stream-reconnecting className="px-4 py-2 text-xs text-fg-dim">
            Live updates reconnecting: {reconnectingCreators.join(", ")}.
          </p>
        )}
        {loadingCreators.length > 0 && (
          <p role="status" data-cells-loading className="px-4 py-2 text-xs text-fg-dim">
            Still loading: {loadingCreators.join(", ")}…
          </p>
        )}
        {inbox.pending.size > 0 && (
          <p role="status" className="p-4 text-xs text-fg-dim">Loading inbox groups…</p>
        )}
        {q.unknownAccount && <FanListEmpty text={CREATOR_UNKNOWN_LINE} />}
        {listState === "empty" && (
          <FanListEmpty
            text={!oweReplyActive || query ? undefined : q.hasMore ? OWE_REPLY_EMPTY_SO_FAR : OWE_REPLY_EMPTY}
            owner={hidden ? undefined : greyOwner}
            unanswered={failed.size > 0}
          />
        )}
        {listState === "skeleton" && <FanListSkeleton />}
        {renderedRows.map((c) => {
          const accountId = chatAccountOf(c, singleAcctId) ?? "";
          const key = rowKey(c);
          const spend = spendMap.get(key);
          return (
            <FanRow
              key={key}
              chat={c}
              accountId={accountId}
              profile={profileMap.get(key)}
              // The larger of the lifetime total and the ledger sum, so OF
              // cache lag on the lifetime figure shows no phantom $0 next to
              // a populated last-buy time; null while spend is unknown.
              totalSpendCents={totalSpendOf(spend, recentSpendMap.get(key))}
              spendCurrency={spend?.currency ?? null}
              subscriptionStatus={spend?.subscription_status ?? null}
              expiredAt={spend?.expired_at ?? null}
              lastPurchase={lastPurchaseMap.get(key) ?? spend?.last_purchase_at ?? null}
              lastPpvPurchase={activity.lastPpvPurchase.get(key) ?? null}
              ppvSent={spend?.ppv?.sent}
              ppvBought={spend?.ppv?.bought}
              ppvHighestCents={spend?.ppv?.highestCents}
              ppvLowestCents={spend?.ppv?.lowestCents}
              inboxGroup={fanInboxGroup(c.withUser.id, inbox.configOf(accountId))}
              selected={selected?.accountId === accountId && sameUserId(selected.fanId, c.withUser.id)}
              oweDot={showOweDots && lastMessageFromFan(c, accountId)}
              account={scope.kind === "all"
                ? accountChips.get(accountId) ?? { color: "#666", name: accountId }
                : null}
              now={now}
              onSelect={selectRow}
              onPressSelect={onPressEnd ? pressSelectRow : undefined}
              onPressEnd={endPress}
              schedulePrefetch={scheduleRowPrefetch}
              cancelPrefetch={cancelRowPrefetch}
              prefetchNow={pressRow}
              selectedRowRef={revealSelectedRow}
              picked={picks?.has(chatRowKey(c))}
              onTogglePick={picks ? togglePick : undefined}
              stale={(grey.has(accountId) || loading.has(accountId)) && !cellDownSet.has(accountId)}
            />
          );
        })}
        {softError && !q.isFetching && (
          <p role="status" className="px-4 pt-2 text-xs text-fg-dim">
            {isDeepRefused(loadError) ? "Reload to load older chats." : `${platformRow(scopePlatform)?.label ?? "OnlyFans"} is busy, try again.`}
          </p>
        )}
        <div
          ref={sentinelRef}
          className={cn(!loadMoreClick && hiddenRows === 0 && cn(MP.ours.FanList.sentinel, "flex items-center justify-center text-fg-dim text-center"))}
        >
          {hiddenRows > 0
            ? <ShowMoreRows count={hiddenRows} onClick={() => dispatchPaging({ type: "showMore" })} />
            : loadMoreClick
            ? <LoadMoreConversations loaded={allRows.length} onClick={loadMoreClick} />
            : oweReplyActive
            ? (q.isFetchingMore
                ? `Scanning… ${oweReplyMatches} owed · scanned ${oweReplyScanned}`
                : fillDone && q.hasMore && !q.isFetching
                  ? (
                    <button
                      type="button"
                      onClick={() => void loadMore("loadmore")}
                      className={cn(MP.ours.FanList.keepScanning, "text-[var(--inf-accent-text,var(--color-accent))] underline underline-offset-2 md:no-underline md:underline-offset-auto md:hover:underline inline-flex items-center")}
                    >
                      scanned {oweReplyScanned} · {oweReplyMatches} owed · keep scanning
                    </button>
                  )
                  : oweReplyMatches > 0 && !q.hasMore
                    ? `${oweReplyMatches} owed · scanned all ${oweReplyScanned}`
                    : "")
            : q.isFetchingMore
              ? "Loading more…"
              : q.isFetching && rows.length > 0
                ? "Refreshing…"
                : rows.length > 0
                  ? "End of inbox."
                  : ""}
        </div>
      </div>
      {aiReplies && <AiRepliesList
        accountIds={aiScopeIds}
        names={new Map(accounts.map((a) => [a.id, a.nickname || a.id]))}
        selected={selected}
        onSelect={selectRow}
        narrow={scopeRows}
        search={query}
        sortedRowsRef={sortedRowsRef}
        inboxGroupOf={(aid, fid) => fanInboxGroup(fid, inbox.configOf(aid))}
      />}
    </div>
  );
}
