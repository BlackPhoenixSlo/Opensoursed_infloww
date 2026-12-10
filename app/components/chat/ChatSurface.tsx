"use client";


import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";

import { fanName } from "@/lib/fanName";
import { proxyImage } from "@/lib/mediaUrl";

import { messagesPaintKey, useChatMessages } from "@/hooks/useChatMessages";
import { fetchOlderSeed, hasRealHistory, mergeSeedIntoMessages, useChatMessagesLocal } from "@/hooks/useChatMessagesLocal";
import { useChatAttribution } from "@/hooks/useChatAttribution";
import { useChatScreen } from "@/hooks/useChatScreen";
import { OPEN_DIALOG, OS_EDGE_PX, useSwipe } from "@/hooks/useSwipe";
import { useSendMessage, type SendStatus } from "@/hooks/useSendMessage";
import { useLikeMessage } from "@/hooks/useLikeMessage";
import { useTogglePinMessage } from "@/hooks/useTogglePinMessage";
import { useChatPinned } from "@/hooks/useChatPinned";
import { useCan, useCapability } from "@/hooks/useCan";
import { ofProfileQuery } from "@/hooks/useAccountAvatar";
import { PHONE, useIsDesktop } from "@/hooks/useIsDesktop";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { setVaultHistory, vaultHistoryKey, type FanVaultHistoryResp } from "@/hooks/useFanVaultHistory";
import { useUnsendMessage } from "@/hooks/useUnsendMessage";
import { useCreateSavedReply } from "@/hooks/useSavedReplies";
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
import { relay, type OFChatItem, type OFMessage } from "@/lib/relay";
import { sameUserId, type FanId } from "@/lib/fanId";
import { perfPaintOnce } from "@/lib/perfLog";
import { patchQueryData } from "@/lib/cacheWrite";
import { errText } from "@/lib/errText";

import { useDetectedFanLanguage } from "./useDetectedFanLanguage";
import { MessageList, newestReadPointer } from "./MessageList";
import { useFanOnline } from "./OnlineDot";
import type { Seen } from "./isFanOnline";
import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import { Composer, type ComposerApi } from "./Composer";
import { LazyFanDrawer } from "./LazyFanDrawer";
import { ChatHeader } from "./ChatHeader";
import { PinnedBar, PinnedPopover } from "./PinnedPanel";
import { quoteFromMessage, type QuotedReply } from "./ReplyStrip";
import { useUnsendChoice } from "./UnsendChoice";
import { chatDrawerReducer, initialChatDrawer } from "./chatDrawer";
import { newBackfillKeys } from "./jumpAnchor";
import { backfillMemo, chatKey, recordBackfilled } from "./chatOpenDedupe";
import { attributionAsks, noteAsks, type Asked } from "./attributionRefresh";
import { useJumpToMessage } from "./useJumpToMessage";
import { useMarkChatRead } from "./useMarkChatRead";
import { ifAlert, ifPrompt } from "@/components/ui/ifConfirm";

const chatSearchMod = lazyModule(() => import("./ChatSearch"));

export type { QuotedReply };

export function ChatSurface({
  accountId, fanId, chat, insightsOpenAtStart, onBack,
  markRead = "onOpen", prefetchWindowMs, onSendStart, onSendSettled, onAdvance, onHoldChange, enterAdvances,
}: {
  accountId: string;
  fanId: number | string;
  chat: OFChatItem;
  insightsOpenAtStart: boolean;
  onBack?: () => void;
  markRead?: "onOpen" | "afterFirstSend";
  prefetchWindowMs?: number;
  onSendStart?: () => void;
  onSendSettled?: (status: SendStatus) => void;
  onAdvance?: (dir: 1 | -1) => void;
  onHoldChange?: (held: boolean) => void;
  enterAdvances?: boolean;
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
      && window.matchMedia("(max-width: 1023px)").matches)),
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

  const threadSettled = handle.headSettled || handle.isError;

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

  // Once per open; the merge only adds missing rows so the OF fetch / realtime patcher stay authoritative (not `initialData`: it fights the patcher).
  const seedHydratedRef = useRef(false);
  useEffect(() => {
    if (seedHydratedRef.current) return;
    if (!accountId || fanId == null) return;
    if (seedQ.rows.length === 0) return;
    seedHydratedRef.current = true;
    patchQueryData<OFMessage[]>(
      qc, ["messages", accountId, fanId],
      (prev) => mergeSeedIntoMessages(prev, seedQ.rows),
    );
  }, [seedQ.rows, accountId, fanId, qc]);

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
    if ((handle.data?.length ?? 0) === 0) return;
    perfPaintOnce(messagesPaintKey(accountId, fanId), "chat.messages", {
      count: handle.data?.length ?? 0,
      ofSettled: handle.headSettled,
      phase: "initial",
    });
  }, [accountId, fanId, handle.data, handle.headSettled]);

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

  const noteSettled = useMarkChatRead({ accountId, fanId, markRead, platformReady: handle.headSettled });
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

  const unsend = useUnsendChoice(unsender);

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
    const t = setTimeout(() => {
      void qc.fetchQuery({
        queryKey: ["fan-history-sync", accountId, fanId],
        staleTime: 10 * 60_000,
        gcTime: 10 * 60_000,
        retry: false,
        queryFn: async ({ signal }) => {
          const resp = await relay.post<{ history?: Partial<FanVaultHistoryResp> | null } | undefined>(
            "/admin/vault/fan-history/sync",
            { account_id: accountId, fan_id: fanId },
            { accountId, priority: "background" },
            signal,
          );
          if (!signal.aborted) await setVaultHistory(qc, accountId, fanId, resp?.history);
          return true;
        },
      }).catch(() => {});
    }, 500);
    return () => clearTimeout(t);
  }, [accountId, fanId, qc]);

  useEffect(() => {
    if (!accountId || fanId == null) return;
    const messages = handle.data ?? [];
    if (messages.length === 0) return;

    const candidates: Array<{
      message_id: string;
      media_ids: number[];
      price_cents: number;
      was_purchased: boolean | null;
      sent_at: string | null;
    }> = [];
    for (const m of messages) {
      // Text key: a Fansly id is a snowflake past 2^53; Number() collapsed distinct messages.
      const mid = String(m.id ?? "");
      if (!/^\d+$/.test(mid) || /^0+$/.test(mid)) continue;
      if (!sameUserId(m.fromUser?.id, ownerUserId)) continue;
      const mediaIds = (m.media ?? [])
        .map((x) => (typeof x.id === "number" ? x.id : Number(x.id)))
        .filter((n) => Number.isFinite(n) && n > 0);
      if (mediaIds.length === 0) continue;
      candidates.push({
        message_id: mid,
        media_ids: mediaIds,
        price_cents: Math.max(0, Math.round((m.price || 0) * 100)),
        // OF also reports isOpened on free sends when the fan opens the chat: meaningless, so only PPV counts.
        was_purchased: (m.price ?? 0) > 0 ? !!m.isOpened : null,
        sent_at: m.createdAt || null,
      });
    }
    // Keyed by id + bought: a PPV the fan unlocks later is sent again so the backend flips its row.
    const keyOf = (c: (typeof candidates)[number]) => `${c.message_id}:${c.was_purchased ? 1 : 0}`;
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

  const [chatsCacheTick, setChatsCacheTick] = useState(0);
  useEffect(() => {
    const unsubscribe = qc.getQueryCache().subscribe((event) => {
      if (event.type !== "added" && event.type !== "updated") return;
      const key = event.query.queryKey;
      if (Array.isArray(key) && key[0] === "chats") {
        // Deferred: observerAdded fires mid-render of ChatList; setState here trips React's warning.
        queueMicrotask(() => setChatsCacheTick((t) => t + 1));
      }
    });
    return unsubscribe;
  }, [qc]);
  const liveChat = useMemo<OFChatItem | null>(() => {
    type Page = { rows: OFChatItem[]; hasMore: boolean };
    type Infinite = { pages: Page[]; pageParams: unknown[] };
    for (const q of qc.getQueryCache().findAll({ queryKey: ["chats"] })) {
      const data = q.state.data as Infinite | undefined;
      if (!data?.pages) continue;
      for (const p of data.pages) {
        for (const c of p.rows) {
          if ((c.__accountId ?? "") === accountId && sameUserId(c.withUser.id, fanId)) {
            return c;
          }
        }
      }
    }
    return null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountId, fanId, qc, chatsCacheTick]);

  const lastReadByPeerId = useMemo<number | null>(
    () => newestReadPointer(chat.lastReadMessageId, liveChat?.lastReadMessageId),
    [chat.lastReadMessageId, liveChat],
  );

  function onQuoteReply(msg: OFMessage) {
    setQuoted(quoteFromMessage(msg));
  }

  const scheduledQ = useServerScheduledSends(accountId, fanId);
  const cancelScheduled = useCancelServerScheduled();
  const mergedMessages: OFMessage[] = useMemo(() => {
    const real = handle.data ?? [];
    const scheduled = scheduledQ.data ?? [];
    if (scheduled.length === 0) return real;
    return [...real, ...scheduled.map((s) => scheduledToPseudoMessage(s, ownerUserId))];
  }, [handle.data, scheduledQ.data, ownerUserId]);
  const realHistory = useMemo(
    () => hasRealHistory(mergedMessages, cachedAtOpen, seedQ.rows),
    [mergedMessages, cachedAtOpen, seedQ.rows],
  );

  const lastReal = handle.data?.[handle.data.length - 1];
  const { language: detectedLanguage, detecting, failed: detectionFailed, translations } = useDetectedFanLanguage(mergedMessages, ownerUserId, accountId, fanId);
  const fanSpokeLastAt = lastReal && !sameUserId(lastReal.fromUser?.id, ownerUserId)
    ? lastReal.createdAt ?? null
    : null;

  // Pinned slice asked of OF directly (one call, cached a minute), because
  // filtering the loaded backlog UNDERCOUNTS: a pin older than the first page
  // is invisible, so a thread holding two rendered "Pinned · 1" — verified live
  // on a thread whose only pin sat outside the head page and showed as none.
  // The backlog filter stays as the fallback for the moment before the fetch
  // resolves, and for any account where the call fails.
  const canPin = useCan(accountId, "pin_message");
  const pinP = useCapability(accountId, "pin_message");
  const pinnedQ = useChatPinned(accountId, fanId, !isPhone && threadSettled);
  const pinnedMessages = useMemo(
    () => (pinnedQ.data?.length ? pinnedQ.data
                                : (handle.data ?? []).filter((m) => m.isPinned)),
    [pinnedQ.data, handle.data],
  );

  const oldestVisibleId = useMemo(() => {
    const first = mergedMessages[0]?.id;
    if (first == null) return null;
    const n = typeof first === "number" ? first : Number(first);
    return Number.isFinite(n) && n > 0 ? n : null;
  }, [mergedMessages]);
  const attributionQ = useChatAttribution(accountId, fanId, oldestVisibleId);
  const attributionMap = attributionQ.data?.by_msg_id ?? null;

  const attributionAsked = useRef<Asked>(new Map());
  const attributionAt = attributionQ.dataUpdatedAt;
  const [attributionRecheck, setAttributionRecheck] = useState(0);
  useEffect(() => {
    if (!accountId || fanId == null) return;
    if (!attributionMap) return;
    const now = Date.now();
    const { ask, recheckAt } = attributionAsks(
      mergedMessages, ownerUserId, attributionMap, attributionAt, attributionAsked.current, now,
    );
    if (ask.length > 0) {
      noteAsks(attributionAsked.current, ask, now);
      qc.invalidateQueries({ queryKey: ["msg-attribution", accountId, fanId] });
    }
    if (recheckAt == null) return;
    const t = setTimeout(() => setAttributionRecheck((n) => n + 1), recheckAt - now);
    return () => clearTimeout(t);
  }, [accountId, fanId, ownerUserId, mergedMessages, attributionMap, attributionAt, qc, attributionRecheck]);

  const fanUsername = chat.withUser.username || profile?.username || liveChat?.withUser.username || fanQ.data?.of_username;
  const headerName = fanName([{ customNickname: fanQ.data?.custom_nickname }, profile, chat.withUser, liveChat?.withUser], chat.withUser.id);

  return (
    <div className="relative flex flex-1 h-full min-h-0 min-w-0 bg-bg overflow-hidden">
      <div ref={threadRef} data-mp-pane="thread" className="@container relative flex flex-col flex-1 min-w-0 min-h-0">
      <ChatHeader
        accountId={accountId} fanId={fanId} chat={chat} onBack={onBack}
        name={headerName} username={fanUsername}
        findOpen={searchOpen} onToggleFind={() => setSearchOpen((v) => !v)}
        refreshing={isRefreshing || handle.isFetching} onRefresh={handleRefresh}
        onOpenNotes={() => dispatchDrawer({ type: "openNotes" })}
        onEditName={() => dispatchDrawer({ type: "editName" })}
        insightsOpen={drawerOpen} onToggleInsights={() => dispatchDrawer({ type: "toggle" })}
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
          onLoadOlder={() => loadOlderSeeded()}
          onPick={jumpToMessage}
          onClose={() => setSearchOpen(false)}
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
            onToggle={() => setPinnedOpen((v) => !v)}
          />
        </div>
      )}

      <MessageList
        messages={mergedMessages}
        ownerUserId={ownerUserId}
        accountId={accountId}
        fanId={fanId}
        isLoading={handle.isLoading}
        isError={handle.isError}
        error={handle.error as Error | null}
        fetchSettled={handle.status === "success" && handle.fetchStatus === "idle"}
        hasRealHistory={realHistory}
        hasOlder={handle.hasOlder}
        loadingOlder={handle.isLoadingOlder}
        olderFailed={handle.olderFailed}
        headSettled={handle.headSettled}
        onLoadOlder={() => { void loadOlderSeeded().catch(() => {}); }}
        onRetry={sender.retry}
        onDiscard={sender.cancelOptimistic}
        onCancelScheduled={(jobId) => {
          if (accountId && fanId != null) {
            cancelScheduled.mutate({ jobId, accountId, fanId });
          }
        }}
        onToggleLike={likeP.mode === "show" ? (msg) => liker.toggle(msg) : undefined}
        likeOff={likeP.mode === "grey" ? likeP.reason : undefined}
        onQuoteReply={onQuoteReply}
        onTogglePin={canPin ? (msg) => pinner.toggle(msg) : undefined}
        pinOff={pinP.mode === "grey" ? pinP.reason : undefined}
        onUnsend={unsend.onUnsend}
        onSaveAsScript={handleSaveAsScript}
        highlightId={highlightId}
        lastReadByPeerId={lastReadByPeerId}
        attribution={attributionMap}
        currentEmployeeName={currentEmployee?.display_name ?? null}
        fanAvatar={proxyImage(chat.withUser.avatar || profile?.avatar || null, accountId) || null}
        fanOnline={fanOnline}
        creatorAvatar={proxyImage(meQ.data?.avatar ?? null, accountId) || null}
        translations={translations}
      />

      {unsend.dialog}

      {canPin && (
        <PinnedPopover
          pinned={pinnedMessages}
          ownerUserId={ownerUserId}
          open={pinnedOpen}
          onClose={() => setPinnedOpen(false)}
          onJumpTo={jumpToMessage}
        />
      )}

      <Composer
        accountId={accountId}
        fanId={fanId}
        fanSpokeLastAt={fanSpokeLastAt}
        fanName={headerName}
        scriptName={fanQ.data?.script_name ?? nameConfig?.fan_address ?? null}
        composerApiRef={composerApiRef}
        quoted={quoted}
        onClearQuoted={() => setQuoted(null)}
        onAdvance={onAdvance}
        onHoldChange={onHoldChange}
        enterAdvances={enterAdvances}
        detectedLanguage={detectedLanguage}
        detecting={detecting}
        detectionFailed={detectionFailed}
        onSend={async (args) => {
          // Before the OF call so the panel closes even if the send errors.
          setPinnedOpen(false);
          const replyMsgId = quoted?.messageId;
          const replySnapshot = quoted
            ? (() => {
                const orig = (handle.data ?? []).find(
                  (m) => sameUserId(m.id, quoted.messageId),
                );
                if (!orig) {
                  return {
                    id: quoted.messageId,
                    text: quoted.preview,
                    fromUser: { id: -1, name: quoted.authorName },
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
          setQuoted(null);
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
          });
        }}
        inflight={sender.inflight}
        canSend={
          // canSend uses liveChat because the click-time prop can keep the composer locked after a scope switch.
          liveChat ? liveChat.canSendMessage !== false : true
        }
        cannotSendReason={liveChat?.canNotSendReason ?? null}
      />

      {drawerOpen && !desktop && (
        <LazyFanDrawer
          open={drawerOpen}
          defer={!threadSettled}
          onClose={() => dispatchDrawer({ type: "close" })}
          accountId={accountId}
          fanId={fanId}
          chat={chat}
          name={headerName}
          onComposeWith={(t) => composerApiRef.current?.applyTemplate(t)}
          focusNotesRequest={drawer.notesRequest}
          focusNicknameRequest={drawer.nicknameRequest}
        />
      )}
      </div>
      {drawerOpen && desktop && (
        <LazyFanDrawer
          pinned
          open={drawerOpen}
          defer={!threadSettled}
          onClose={() => dispatchDrawer({ type: "close" })}
          accountId={accountId}
          fanId={fanId}
          chat={chat}
          name={headerName}
          onComposeWith={(t) => composerApiRef.current?.applyTemplate(t)}
          focusNotesRequest={drawer.notesRequest}
          focusNicknameRequest={drawer.nicknameRequest}
        />
      )}
    </div>
  );
}
