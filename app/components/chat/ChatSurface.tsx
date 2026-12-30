"use client";


import { useQuery, useQueryClient } from "@tanstack/react-query";
import { memo, useCallback, useEffect, useMemo, useReducer, useRef, useState, useSyncExternalStore } from "react";

import { fanName, fanSources } from "@/lib/fanName";
import { CHAT_HEADER_AVATAR_CSS_PX, proxyImage, thumbWidth } from "@/lib/mediaUrl";

import { messagesPaintKey, useChatMessages } from "@/hooks/useChatMessages";
import { useMediaReadyRetry } from "@/hooks/useMediaReadyRetry";
import { fetchOlderSeed, hasRealHistory, mergePendingSeed, mergeSeedIntoMessages, savedRowsOnly, useChatMessagesLocal, useSeedIntoThread } from "@/hooks/useChatMessagesLocal";
import { msgAttributionKey, useChatAttribution, type AttributionEntry, type AttributionResponse } from "@/hooks/useChatAttribution";
import { useChatScreen } from "@/hooks/useChatScreen";
import { OPEN_DIALOG, OS_EDGE_PX, useSwipe } from "@/hooks/useSwipe";
import { useSendMessage, type SendStatus } from "@/hooks/useSendMessage";
import { useLikeMessage } from "@/hooks/useLikeMessage";
import { useTogglePinMessage } from "@/hooks/useTogglePinMessage";
import { useChatPinned } from "@/hooks/useChatPinned";
import { useAccountPlatform, useCan, useCapability } from "@/hooks/useCan";
import { ofProfileQuery } from "@/hooks/useAccountAvatar";
import { BELOW_LG, PHONE, useIsDesktop } from "@/hooks/useIsDesktop";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { setVaultHistory, vaultHistoryKey, type FanVaultHistoryResp } from "@/hooks/useFanVaultHistory";
import { useUnsendMessage } from "@/hooks/useUnsendMessage";
import { useCreateSavedReply } from "@/hooks/useCreateSavedReply";
import { scriptDraftFromMessage } from "@/lib/messageScripts";
import { useAccountConfig } from "@/hooks/useAccountConfig";
import { useFan } from "@/hooks/useFan";
import { ofUserNameKey, useCachedOFUser, type OFUserName } from "@/hooks/useOFUser";
import { useRosterCountActions } from "@/hooks/useRosterCounts";
import { useViewLease } from "@/hooks/useViewLease";
import {
  useServerScheduledSends,
  scheduledToPseudoMessage,
  useCancelServerScheduled,
} from "@/hooks/useServerScheduledSends";
import { useEmployee } from "@/contexts/EmployeeContext";
import { useStableHandler } from "@/hooks/useStableHandler";
import { relay, shownThreadError, type OFChatItem, type OFMessage } from "@/lib/relay";
import { exactIds, fanIdFromParam, mediaVaultId, sameUserId, type FanId } from "@/lib/fanId";
import { perfPaintOnce } from "@/lib/perfLog";
import { patchQueryData } from "@/lib/cacheWrite";
import { scheduleDeferredNotify } from "@/lib/frameNotify";
import { errText } from "@/lib/errText";

import { useDetectedFanLanguage } from "./useDetectedFanLanguage";
import { MessageList } from "./MessageList";
import { useFanOnline } from "./OnlineDot";
import type { Seen } from "./isFanOnline";
import { useLazyModule } from "@/lib/lazyModule";
import { Composer, type ComposerApi, type ComposerProps } from "./Composer";
import { LazyFanDrawer } from "./LazyFanDrawer";
import { ChatHeader } from "./ChatHeader";
import { PinnedBar, PinnedPopover } from "./PinnedPanel";
import { quoteFromMessage, type QuotedReply } from "./ReplyStrip";
import { useUnsendChoice } from "./UnsendChoice";
import { chatDrawerReducer, initialChatDrawer } from "./chatDrawer";
import { chatsKeyCoversAccount, findLiveChat, newestOutgoing, newestReadPointer, sameChatSurfaceRow, useSeenPointerPoll } from "./chatSurfaceLive";
import type { PickedTemplate } from "./pickedTemplate";
import { newBackfillKeys } from "./jumpAnchor";
import { backfillMemo, chatKey, recordBackfilled } from "./chatOpenDedupe";
import { findPriorSend } from "./priorSend";
import { attributionAsks, noteAsks, type Asked } from "./attributionRefresh";
import { useJumpToMessage } from "./useJumpToMessage";
import { useMarkChatRead } from "./useMarkChatRead";
import type { PressHold } from "./pressHold";
import { chatPreview } from "./chatPreview";
import { chatSearchMod } from "./chatChunks";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { MP } from "@/lib/messagesPro";
import { ifAlert, ifPrompt } from "@/components/ui/ifConfirm";

const THREAD_SETTLE_CAP_MS = 8_000;

export type { QuotedReply };

export const ChatSurface = memo(function ChatSurface({
  accountId, fanId, chat, insightsOpenAtStart, onBack,
  markRead = "onOpen", pressHold, prefetchWindowMs, onSendStart, onSendSettled, onAdvance, onHoldChange, enterAdvances, afterSend,
}: {
  accountId: string;
  fanId: number | string;
  chat: OFChatItem;
  insightsOpenAtStart: boolean;
  onBack?: () => void;
  markRead?: "onOpen" | "afterFirstSend";
  pressHold?: PressHold;
  prefetchWindowMs?: number;
  onSendStart?: () => void;
  onSendSettled?: (status: SendStatus) => void;
  onAdvance?: (dir: 1 | -1) => void;
  onHoldChange?: (held: boolean) => void;
  enterAdvances?: boolean;
  afterSend?: (jump: boolean) => void;
}) {
  const { current: currentEmployee } = useEmployee();
  const qc = useQueryClient();
  useChatScreen(accountId, fanId);
  useViewLease(accountId ? [accountId] : [], "chat");
  const { refreshOne: refreshRosterOne } = useRosterCountActions();

  const [drawer, dispatchDrawer] = useReducer(
    chatDrawerReducer,
    insightsOpenAtStart,
    (atStart) => initialChatDrawer(atStart && !(typeof window !== "undefined"
      && window.matchMedia(BELOW_LG).matches)),
  );
  const drawerOpen = drawer.open;
  const [quoted, setQuoted] = useState<QuotedReply | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  const chatSearch = useLazyModule(chatSearchMod, searchOpen);
  const [pinnedOpen, setPinnedOpen] = useState(false);
  const composerApiRef = useRef<ComposerApi | null>(null);
  const threadRef = useRef<HTMLDivElement>(null);
  useSwipe(threadRef, {
    enabled: !!onBack && !drawerOpen, dir: "right", onSwipe: () => onBack?.(), sheet: { panel: threadRef },
    edgeGuard: OS_EDGE_PX, ignoreWhile: OPEN_DIALOG,
  });

  const desktop = useIsDesktop();
  const isPhone = useMediaQuery(PHONE);

  const handle = useChatMessages({
    accountId, fanId, enabled: true, prefetchWindowMs, peek: markRead === "afterFirstSend",
  });

  const openChat = chatKey(accountId, fanId);
  const [cappedChat, setCappedChat] = useState<string | null>(null);
  const settledWithoutCap = handle.headSettled || handle.isError;
  useEffect(() => {
    if (settledWithoutCap) return;
    const t = setTimeout(() => setCappedChat(openChat), THREAD_SETTLE_CAP_MS);
    return () => clearTimeout(t);
  }, [openChat, settledWithoutCap]);
  const threadSettled = settledWithoutCap || cappedChat === openChat;
  useMediaReadyRetry(openChat, handle.data, handle.dataUpdatedAt, handle.refetch);

  const meQ = useQuery({
    ...ofProfileQuery(accountId),
    enabled: !!accountId && threadSettled,
    staleTime: 60 * 60 * 1000,
  });

  // On every platform the Creator's own user id is the account id (fetchOwnProfile rejects any other).
  const ownerUserId: FanId = accountId;

  // Separate cache key from ["messages"]: two queryFns on one key would race. Not gated on isPending: the messages cache is persisted, so ledger-synthesized TIP rows (render only via this seed) would go missing.
  const seedQ = useChatMessagesLocal({
    enabled: true,
    accountId,
    fanId,
  });
  const [cachedAtOpen] = useState(() => new Set(
    (qc.getQueryData<OFMessage[]>(["messages", accountId, fanId]) ?? []).map((m) => String(m.id)),
  ));

  useSeedIntoThread(seedQ, accountId, fanId, chat.lastMessage?.id);
  const realMessages = useMemo(
    () => mergePendingSeed(handle.data, seedQ.rows, seedQ.partial, accountId, fanId, chat.lastMessage?.id),
    [handle.data, seedQ.rows, seedQ.partial, accountId, fanId, chat.lastMessage?.id],
  );
  const savedOnly = useMemo(
    () => !handle.liveHead && savedRowsOnly(realMessages, new Set(seedQ.rows.map((m) => String(m.id)))),
    [handle.liveHead, realMessages, seedQ.rows],
  );
  const threadError = shownThreadError(handle, savedOnly);

  // Once OF supplies a cursor, deeper seed rows cannot move it into a gap.
  const loadOlderSeeded = useCallback(async () => {
    if (handle.isLoadingOlder) return handle.loadOlder();
    const cursor = handle.olderCursor();
    if (cursor != null && accountId && fanId != null) {
      void fetchOlderSeed(accountId, fanId, cursor).then((rows) => {
        if (rows.length === 0) return;
        patchQueryData<OFMessage[]>(
          qc, ["messages", accountId, fanId],
          (prev) => mergeSeedIntoMessages(prev, rows),
        );
      });
    }
    return handle.loadOlder();
  }, [handle, accountId, fanId, qc]);

  const { highlightId, jumpToMessage } = useJumpToMessage({
    accountId, fanId, handle, loadOlder: loadOlderSeeded, onJump: () => setSearchOpen(false),
  });

  useEffect(() => {
    if (!accountId || fanId == null) return;
    if (realMessages.length === 0) return;
    perfPaintOnce(messagesPaintKey(accountId, fanId), "chat.messages", {
      count: realMessages.length,
      ofSettled: handle.headSettled,
      phase: "initial",
    });
  }, [accountId, fanId, realMessages, handle.headSettled]);

  const fanQ = useFan(accountId, fanId);
  const nameConfig = useAccountConfig(fanQ.isFetched && !fanQ.data?.script_name ? accountId : null).data;

  const profile = useCachedOFUser<OFUserName & Seen>(accountId, fanId);
  const fanOnline = useFanOnline(accountId, fanId, chat, profile);

  const [isRefreshing, setIsRefreshing] = useState(false);
  const handleRefresh = useCallback(async () => {
    if (!accountId || fanId == null) return;
    setIsRefreshing(true);
    try {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["messages", accountId, fanId] }),
        qc.invalidateQueries({ queryKey: ofUserNameKey(accountId, fanId) }),
        qc.invalidateQueries({ queryKey: ["fan", accountId, fanId] }),
        qc.invalidateQueries({
          queryKey: ["fan-chat-media", accountId, fanId],
          exact: false,
        }),
        qc.invalidateQueries({
          queryKey: ["fan-ppv-history", accountId, fanId],
          exact: false,
        }),
        qc.invalidateQueries({ queryKey: ["last-purchases", accountId] }),
        refreshRosterOne(accountId),
        qc.invalidateQueries({ queryKey: ["chat-folders", accountId] }),
        // Inline rescrape (not the automation queue): lands in ~1-2s even while a bulk sweep hogs the lane.
        relay
          .post(
            `/admin/messages/${accountId}/${fanId}/rescrape-now`,
            undefined,
            { accountId },
          )
          .catch(() => { }),
      ]);
    } finally {
      setIsRefreshing(false);
    }
  }, [qc, accountId, fanId, refreshRosterOne]);

  const noteSettled = useMarkChatRead({ accountId, fanId, markRead, platformReady: handle.headSettled, held: !handle.liveHead, hold: pressHold });
  const settleSend = useCallback((status: SendStatus) => {
    onSendSettled?.(status);
    noteSettled(status);
  }, [onSendSettled, noteSettled]);
  const sender = useSendMessage({
    accountId,
    fanId,
    fromUserId: ownerUserId,
    fromUserName: meQ.data?.name ?? meQ.data?.username ?? "you",
    hookHandle: handle,
    onStart: onSendStart,
    onSettled: settleSend,
  });
  const liker = useLikeMessage(accountId, fanId);
  const likeP = useCapability(accountId, "like_message");
  const pinner = useTogglePinMessage(accountId, fanId);
  const unsender = useUnsendMessage(accountId, fanId);

  const platform = useAccountPlatform(accountId);
  const unsend = useUnsendChoice(unsender, platform);

  const { mutateAsync: createScript } = useCreateSavedReply(accountId);
  const handleSaveAsScript = useCallback(async (msg: OFMessage) => {
    const draft = scriptDraftFromMessage(msg);
    const title = await ifPrompt("Save as script. Title:", { defaultValue: draft.title ?? "", confirmLabel: "Save" });
    if (title === null) return;
    try {
      await createScript({ ...draft, title: title.trim() || null });
    } catch (err) {
      const reason = errText(err);
      await ifAlert(`Couldn't save the script: ${reason}`);
    }
  }, [createScript]);

  useEffect(() => {
    if (!accountId || fanId == null) return;
    const messages = handle.data ?? [];
    if (messages.length === 0) return;

    const candidates: Array<{
      message_id: string;
      media_ids: FanId[];
      price_cents: number;
      was_purchased: boolean | null;
      sent_at: string | null;
    }> = [];
    for (const m of messages) {
      // Text key: a Fansly id is a snowflake past 2^53; Number() collapsed distinct messages.
      const mid = String(m.id ?? "");
      if (!/^\d+$/.test(mid) || /^0+$/.test(mid)) continue;
      if (!sameUserId(m.fromUser?.id, ownerUserId)) continue;
      const media = m.media ?? [];
      const groups = media.some((x) => x.grantBought !== undefined)
        ? [media.filter((x) => x.grantBought), media.filter((x) => !x.grantBought)].map((g, i) => ({ g, bought: i === 0 && !!m.isOpened }))
        : [{ g: media, bought: !!m.isOpened }];
      for (const { g, bought } of groups) {
        const mediaIds = exactIds(g.map(mediaVaultId));
        if (mediaIds.length === 0) continue;
        candidates.push({
          message_id: mid,
          media_ids: mediaIds,
          price_cents: Math.max(0, Math.round((m.price || 0) * 100)),
          // OF also reports isOpened on free sends when the fan opens the chat: meaningless, so only PPV counts.
          was_purchased: (m.price ?? 0) > 0 ? bought : null,
          sent_at: m.createdAt || null,
        });
      }
    }
    // Keyed by id + bought: a PPV the fan unlocks later is sent again so the backend flips its row.
    const vaultKeyed = new Set(messages.filter((m) => m.media?.some((x) => x.vaultMediaId)).map((m) => String(m.id)));
    const grantSplit = new Set(messages.filter((m) => m.media?.some((x) => x.grantBought !== undefined)).map((m) => String(m.id)));
    const keyOf = (c: (typeof candidates)[number]) =>
      `${c.message_id}:${c.was_purchased ? 1 : 0}${vaultKeyed.has(c.message_id) ? ":v" : ""}${grantSplit.has(c.message_id) ? `:${[...c.media_ids].sort().join(",")}` : ""}`;
    const firstByKey = new Map<string, (typeof candidates)[number]>();
    for (const c of candidates) if (!firstByKey.has(keyOf(c))) firstByKey.set(keyOf(c), c);
    if (!firstByKey.size) return;
    const memo = backfillMemo(qc, chatKey(accountId, fanId));
    const backfill = async () => {
      while (memo.pending) await memo.pending;
      const keys = newBackfillKeys(memo.seen, [...firstByKey.keys()]);
      if (keys.length === 0) return;
      const items = keys.map((k) => firstByKey.get(k)!);
      memo.pending = relay
        .post<{ inserted?: number; updated?: number; history?: Partial<FanVaultHistoryResp> | null } | undefined>(
          "/admin/vault/sends/backfill",
          { account_id: accountId, fan_id: fanId, items },
          { cellAccountId: accountId },
        )
        .then(async (resp) => {
          recordBackfilled(memo.seen, keys);
          if ((resp?.inserted ?? 0) === 0 && (resp?.updated ?? 0) === 0) return;
          if (!(await setVaultHistory(qc, accountId, fanId, resp?.history))) {
            await qc.invalidateQueries({ queryKey: vaultHistoryKey(accountId, fanId) });
          }
        })
        .catch((err) => console.warn("[vault backfill] failed", err))
        .finally(() => { memo.pending = undefined; });
    };
    void backfill();
  }, [accountId, fanId, handle.data, ownerUserId, qc]);

  const needPreviewRef = useRef(handle.isLoading && realMessages.length === 0);
  needPreviewRef.current = handle.isLoading && realMessages.length === 0;
  const liveStoreRef = useRef<{ accountId: string; fanId: FanId; row: OFChatItem | null } | null>(null);
  if (!liveStoreRef.current) {
    liveStoreRef.current = { accountId, fanId, row: findLiveChat(qc, accountId, fanId) };
  }
  const liveListenersRef = useRef<Set<() => void> | null>(null);
  if (!liveListenersRef.current) liveListenersRef.current = new Set();
  const subscribeLive = useCallback((cb: () => void) => {
    const set = liveListenersRef.current!;
    set.add(cb);
    return () => { set.delete(cb); };
  }, []);
  const getLiveState = useCallback(() => liveStoreRef.current!, []);
  const liveState = useSyncExternalStore(subscribeLive, getLiveState, getLiveState);
  const liveMatches = liveState.accountId === accountId && sameUserId(liveState.fanId, fanId);
  const liveChat = liveMatches ? liveState.row : findLiveChat(qc, accountId, fanId);
  const liveChatRef = useRef(liveChat);
  liveChatRef.current = liveChat;
  const liveMatchesRef = useRef(liveMatches);
  liveMatchesRef.current = liveMatches;
  useEffect(() => {
    let alive = true;
    let queued = false;
    const sync = () => {
      const next = findLiveChat(qc, accountId, fanId);
      if (!next && liveMatchesRef.current && liveChatRef.current) return;
      if (liveMatchesRef.current && sameChatSurfaceRow(liveChatRef.current, next, needPreviewRef.current)) return;
      liveChatRef.current = next;
      liveMatchesRef.current = true;
      const prev = liveStoreRef.current!;
      if (
        prev.accountId === accountId
        && sameUserId(prev.fanId, fanId)
        && sameChatSurfaceRow(prev.row, next, needPreviewRef.current)
      ) return;
      liveStoreRef.current = { accountId, fanId, row: next };
      for (const cb of liveListenersRef.current!) cb();
    };
    const scheduleSync = () => {
      if (queued) return;
      queued = true;
      // Deferred: observerAdded fires mid-render of ChatList; setState here trips React's warning.
      scheduleDeferredNotify(() => {
        queued = false;
        if (alive) sync();
      });
    };
    scheduleSync();
    const unsubscribe = qc.getQueryCache().subscribe((event) => {
      if (event.type !== "added" && event.type !== "updated" && event.type !== "removed") return;
      if (event.type === "updated" && event.action.type !== "success" && event.action.type !== "setState") return;
      if (chatsKeyCoversAccount(event.query.queryKey, accountId)) scheduleSync();
    });
    return () => {
      alive = false;
      unsubscribe();
    };
  }, [qc, accountId, fanId]);

  const preview = useMemo(() => chatPreview(liveChat?.lastMessage ? liveChat : chat), [liveChat, chat]);

  const isOnlyFans = platform === "onlyfans";
  const knownReadPointer = newestReadPointer(chat.lastReadMessageId, liveChat?.lastReadMessageId);
  const outgoing = useMemo(() => newestOutgoing(realMessages, ownerUserId), [realMessages, ownerUserId]);
  const lastReadByPeerId = useSeenPointerPoll(
    accountId, fanId, outgoing, knownReadPointer, isOnlyFans,
  );

  const onQuoteReply = useCallback((msg: OFMessage) => {
    setQuoted(quoteFromMessage(msg));
  }, []);

  const scheduledQ = useServerScheduledSends(accountId, fanId);
  const cancelScheduled = useCancelServerScheduled();
  const mergedMessages: OFMessage[] = useMemo(() => {
    const scheduled = scheduledQ.data ?? [];
    if (scheduled.length === 0) return realMessages;
    return [...realMessages, ...scheduled.map((s) => scheduledToPseudoMessage(s, ownerUserId))];
  }, [realMessages, scheduledQ.data, ownerUserId]);
  const realHistory = useMemo(
    () => hasRealHistory(mergedMessages, cachedAtOpen, seedQ.isLoading ? null : seedQ.rows),
    [mergedMessages, cachedAtOpen, seedQ.isLoading, seedQ.rows],
  );

  const lastReal = realMessages[realMessages.length - 1];
  const { language: detectedLanguage, detecting, failed: detectionFailed, translations } = useDetectedFanLanguage(mergedMessages, ownerUserId, accountId, fanId);
  const fanSpokeLastAt = lastReal && !sameUserId(lastReal.fromUser?.id, ownerUserId)
    ? lastReal.createdAt ?? null
    : null;

  const canPin = useCan(accountId, "pin_message");
  const pinP = useCapability(accountId, "pin_message");
  const replyP = useCapability(accountId, "reply_to_message_id");
  const prevLoadedPinnedRef = useRef<OFMessage[]>([]);
  const loadedPinned = useMemo(() => {
    const next = (handle.data ?? []).filter((m) => m.isPinned);
    const prev = prevLoadedPinnedRef.current;
    if (next.length === prev.length && next.every((m, i) => m === prev[i])) return prev;
    prevLoadedPinnedRef.current = next;
    return next;
  }, [handle.data]);
  const knownPinCount = liveChat?.countPinnedMessages ?? chat.countPinnedMessages;
  const needPinnedRead = !isPhone && threadSettled && knownPinCount !== 0 && handle.hasOlder;
  const pinnedQ = useChatPinned(accountId, fanId, needPinnedRead);
  const pinnedMessages = useMemo(
    () => (pinnedQ.data?.length ? pinnedQ.data : loadedPinned),
    [pinnedQ.data, loadedPinned],
  );

  const oldestVisibleId = useMemo(() => {
    const first = mergedMessages[0]?.id;
    return first == null ? null : fanIdFromParam(String(first));
  }, [mergedMessages]);
  const attributionQ = useChatAttribution(accountId, fanId, oldestVisibleId);
  const attributionMap = attributionQ.data?.by_msg_id ?? null;

  const attributionAsked = useRef<Asked>(new Map());
  const attributionAt = attributionQ.dataUpdatedAt;
  const attributionFetching = attributionQ.isFetching;
  const [attributionRecheck, setAttributionRecheck] = useState(0);
  useEffect(() => {
    if (!accountId || fanId == null) return;
    if (!attributionMap || attributionFetching) return;
    const now = Date.now();
    const { ask, recheckAt } = attributionAsks(
      mergedMessages, ownerUserId, attributionMap, attributionAt, attributionAsked.current, now,
    );
    if (ask.length > 0) {
      noteAsks(attributionAsked.current, ask, now);
      qc.invalidateQueries({ queryKey: msgAttributionKey(accountId, fanId) });
    }
    if (recheckAt == null) return;
    const t = setTimeout(() => setAttributionRecheck((n) => n + 1), recheckAt - now);
    return () => clearTimeout(t);
  }, [accountId, fanId, ownerUserId, mergedMessages, attributionMap, attributionAt, attributionFetching, qc, attributionRecheck]);

  const onCloseDrawer = useCallback(() => dispatchDrawer({ type: "close" }), []);
  const onOpenNotes = useCallback(() => dispatchDrawer({ type: "openNotes" }), []);
  const onEditName = useCallback(() => dispatchDrawer({ type: "editName" }), []);
  const onToggleInsights = useCallback(() => dispatchDrawer({ type: "toggle" }), []);
  const onToggleFind = useCallback(() => setSearchOpen((v) => !v), []);
  const onCloseSearch = useCallback(() => setSearchOpen(false), []);
  const onTogglePinned = useCallback(() => setPinnedOpen((v) => !v), []);
  const onClosePinned = useCallback(() => setPinnedOpen(false), []);
  const onComposeWith = useCallback((t: PickedTemplate) => composerApiRef.current?.applyTemplate(t), []);
  const onClearQuoted = useCallback(() => setQuoted(null), []);
  const priorSend = useStableHandler((text: string, target?: { accountId: string; fanId: FanId }) => {
    const visible = mergedMessages.length > 0 ? mergedMessages : (handle.isLoading && preview ? [preview] : mergedMessages);
    if (target) {
      const same = target.accountId === accountId && sameUserId(target.fanId, fanId);
      const cached = qc.getQueryData<OFMessage[]>(["messages", target.accountId, target.fanId]);
      const attr = qc.getQueriesData<AttributionResponse>({ queryKey: msgAttributionKey(target.accountId, target.fanId) })
        .reduce<Record<string, AttributionEntry>>((acc, [, d]) => (d?.by_msg_id ? { ...acc, ...d.by_msg_id } : acc), {});
      return findPriorSend(text, cached?.length ? cached : (same ? visible : []), target.accountId, Object.keys(attr).length ? attr : (same ? attributionMap : null));
    }
    return findPriorSend(text, visible, ownerUserId, attributionMap);
  });
  const onLoadOlderMsg = useStableHandler(() => { void loadOlderSeeded().catch(() => {}); });
  const onRetryMsg = useStableHandler(sender.retry);
  const onDiscardMsg = useStableHandler(sender.cancelOptimistic);
  const onCancelScheduledMsg = useStableHandler((jobId: number) => {
    if (accountId && fanId != null) cancelScheduled.mutate({ jobId, accountId, fanId });
  });
  const onToggleLikeMsg = useStableHandler((msg: OFMessage) => liker.toggle(msg));
  const onTogglePinMsg = useStableHandler((msg: OFMessage) => pinner.toggle(msg));
  const onUnsendMsg = useStableHandler((msg: OFMessage) => unsend.onUnsend?.(msg));
  const onComposerSend = useStableHandler(async (
    args: Parameters<ComposerProps["onSend"]>[0],
    opts?: Parameters<ComposerProps["onSend"]>[1],
  ) => {
    // Before the OF call so the panel closes even if the send errors.
    setPinnedOpen(false);
    const hasExplicitQuote = !!opts && "quote" in opts;
    const activeQuote = hasExplicitQuote ? opts.quote ?? null : quoted;
    const replyMsgId = activeQuote?.messageId;
    const replySnapshot = activeQuote
      ? (() => {
          const orig = realMessages.find(
            (m) => sameUserId(m.id, activeQuote.messageId),
          );
          if (!orig) {
            return {
              id: activeQuote.messageId,
              text: activeQuote.preview,
              fromUser: { id: -1, name: activeQuote.authorName },
            };
          }
          return {
            id: orig.id,
            text: orig.text,
            fromUser: orig.fromUser,
            createdAt: orig.createdAt,
            mediaCount: orig.mediaCount,
          };
        })()
      : null;
    if (activeQuote && (!hasExplicitQuote || sameUserId(quoted?.messageId, activeQuote.messageId))) {
      setQuoted(null);
    }
    return sender.send({
      text: args.text,
      price: args.price,
      lockedText: args.lockedText,
      attached: args.attached,
      previews: args.previews,
      scheduledAt: args.scheduledAt,
      replyToMessageId: replyMsgId,
      replyToMessage: replySnapshot,
      taggedUsers: args.taggedUsers,
      giphyId: args.giphyId,
      uploads: args.uploads,
      savedReplyId: args.savedReplyId,
      script: args.script,
      clickedAt: args.clickedAt,
    });
  });

  const fanUsername = chat.withUser.username || profile?.username || liveChat?.withUser.username || fanQ.data?.of_username;
  const headerName = fanName(fanSources((liveChat ?? chat).withUser, profile, fanQ.data), chat.withUser.id);
  const fanDrawer = drawerOpen && (
    <ErrorBoundary scope="fan-insights" resetKey={openChat} compact className={desktop ? MP.panes.insights : undefined}>
      <LazyFanDrawer
        pinned={desktop}
        open={drawerOpen}
        defer={!threadSettled}
        onClose={onCloseDrawer}
        accountId={accountId}
        fanId={fanId}
        chat={chat}
        name={headerName}
        onComposeWith={onComposeWith}
        focusNotesRequest={drawer.notesRequest}
        focusNicknameRequest={drawer.nicknameRequest}
      />
    </ErrorBoundary>
  );

  return (
    <div className="relative flex flex-1 h-full min-h-0 min-w-0 bg-bg overflow-clip">
      <div ref={threadRef} data-mp-pane="thread" className="@container relative flex flex-col flex-1 min-w-0 min-h-0">
      <ChatHeader
        accountId={accountId} fanId={fanId} chat={chat} onBack={onBack}
        name={headerName} username={fanUsername}
        findOpen={searchOpen} onToggleFind={onToggleFind}
        refreshing={isRefreshing || (handle.isFetching && threadError == null)} onRefresh={handleRefresh}
        onOpenNotes={onOpenNotes}
        onEditName={onEditName}
        insightsOpen={drawerOpen} onToggleInsights={onToggleInsights}
      />

      {searchOpen && chatSearch && (
        <chatSearch.ChatSearch
          accountId={accountId}
          fanId={fanId}
          messages={mergedMessages}
          ownerUserId={ownerUserId}
          hasOlder={handle.hasOlder}
          loadingOlder={handle.isLoadingOlder}
          olderFailed={handle.olderFailed}
          onLoadOlder={loadOlderSeeded}
          onPick={jumpToMessage}
          onClose={onCloseSearch}
        />
      )}

      {/* PinnedBar is hidden below md — it eats a row of vertical space
       *  and the popover overlays don't fit comfortably on a 360px screen.
       *  Pinned messages are still visible inline (📌 badges on bubbles)
       *  and the desktop bar is unchanged. */}
      {canPin && (
        <div className="hidden md:block">
          <PinnedBar
            pinned={pinnedMessages}
            open={pinnedOpen}
            onToggle={onTogglePinned}
          />
        </div>
      )}

      <ErrorBoundary scope="message-list" resetKey={openChat} compact className="flex-1 min-h-0">
        <MessageList
          messages={mergedMessages}
          ownerUserId={ownerUserId}
          accountId={accountId}
          fanId={fanId}
          isLoading={handle.isLoading && threadError == null}
          isError={threadError != null}
          error={threadError as Error | null}
          fetchSettled={handle.status === "success" && handle.fetchStatus === "idle"}
          hasRealHistory={realHistory}
          hasOlder={handle.hasOlder}
          loadingOlder={handle.isLoadingOlder}
          olderFailed={handle.olderFailed}
          headSettled={handle.headSettled}
          onLoadOlder={onLoadOlderMsg}
          onRetry={onRetryMsg}
          onDiscard={onDiscardMsg}
          onCancelScheduled={onCancelScheduledMsg}
          onToggleLike={likeP.mode === "show" ? onToggleLikeMsg : undefined}
          likeOff={likeP.mode === "grey" ? likeP.reason : undefined}
          onQuoteReply={replyP.mode === "show" ? onQuoteReply : undefined}
          onTogglePin={canPin ? onTogglePinMsg : undefined}
          pinOff={pinP.mode === "grey" ? pinP.reason : undefined}
          onUnsend={unsend.onUnsend ? onUnsendMsg : undefined}
          onSaveAsScript={handleSaveAsScript}
          highlightId={highlightId}
          lastReadByPeerId={lastReadByPeerId}
          attribution={attributionMap}
          currentEmployeeName={currentEmployee?.display_name ?? null}
          fanAvatar={proxyImage(chat.withUser.avatar || profile?.avatar || null, accountId, null, thumbWidth(CHAT_HEADER_AVATAR_CSS_PX), "cover") || null}
          fanOnline={fanOnline}
          creatorAvatar={proxyImage(meQ.data?.avatar ?? null, accountId, null, thumbWidth(CHAT_HEADER_AVATAR_CSS_PX), "cover") || null}
          translations={translations}
          preview={preview}
        />
      </ErrorBoundary>

      {unsend.dialog}

      {canPin && (
        <PinnedPopover
          pinned={pinnedMessages}
          ownerUserId={ownerUserId}
          open={pinnedOpen}
          onClose={onClosePinned}
          onJumpTo={jumpToMessage}
        />
      )}

      <ErrorBoundary scope="composer" resetKey={openChat} compact>
        <Composer
          accountId={accountId}
          fanId={fanId}
          fanSpokeLastAt={fanSpokeLastAt}
          fanName={headerName}
          scriptName={fanQ.data?.script_name ?? nameConfig?.fan_address ?? null}
          composerApiRef={composerApiRef}
          quoted={quoted}
          onClearQuoted={onClearQuoted}
          onAdvance={onAdvance}
          onHoldChange={onHoldChange}
          enterAdvances={enterAdvances}
          afterSend={afterSend}
          detectedLanguage={detectedLanguage}
          detecting={detecting}
          detectionFailed={detectionFailed}
          onSend={onComposerSend}
          priorSend={priorSend}
          inflight={sender.inflight}
          canSend={
            // canSend uses liveChat because the click-time prop can keep the composer locked after a scope switch.
            liveChat ? liveChat.canSendMessage !== false : true
          }
          cannotSendReason={liveChat?.canNotSendReason ?? null}
        />
      </ErrorBoundary>

      {!desktop && fanDrawer}
      </div>
      {desktop && fanDrawer}
    </div>
  );
});
