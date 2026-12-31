"use client";


import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState, useSyncExternalStore, type ReactNode } from "react";

import * as ageClock from "@/lib/ageClock";

import { describeLoadError, isRateLimited, type OFMessage } from "@/lib/relay";
import { compareFanIds, isValidFanId, type FanId } from "@/lib/fanId";
import type { RetryOpts } from "@/lib/sendStash";
import { cn } from "@/lib/utils";
import { useEffectiveTranslateMode, useHideOriginal, useTranslateTarget } from "@/hooks/useTranslateMode";
import { useCanOrFallback } from "@/hooks/useCan";
import { useAccountRow } from "@/hooks/useAccountRow";
import { useChatOpenSettle } from "@/hooks/useVisibleWait";
import { chatOpenState } from "@/lib/perfSpans";
import { accountPlatform, platformRow } from "@/lib/platform";
import { type BubbleTranslation } from "@/hooks/useTranslations";
import { useFanLanguage } from "@/lib/fanLanguage";
import { pickEagerMediaIds } from "@/components/chat/MediaTile";
import { useMediaViews, type RowChoices } from "./MessageMedia";
import { automationLabel } from "@/lib/automationLabel";
import type { AttributionEntry } from "@/hooks/useChatAttribution";
import { withdrawnLines, type WithdrawnLine } from "@/lib/withdrawnLines";
import { MP } from "@/lib/messagesPro";
import { ofPlainText } from "@/lib/ofRichText";
import { Skeleton } from "@/components/ui/Skeleton";
import { Bubble } from "./MessageBubble";
import {
  dateDividerLabel, DateSeparator, localDateKey, messageRuns, resolveSide, type RunLabel,
} from "./messageListParts";
import { useThreadTranslations, type ThreadTranslations } from "./useDetectedFanLanguage";
import { rowClearsOlderSentinel, rowsAboveInUse } from "./threadPin";
import { THREAD_WINDOW_INIT, threadWindowReducer, windowStart } from "./threadWindow";
import { useThreadPin } from "./useThreadPin";

export { dateDividerLabel, messageRuns, type RunLabel } from "./messageListParts";
export { mediaTileBox } from "./MessageMedia";

const NO_EAGER: Set<string> = new Set();
const LOADING_W = ["w-40", "w-56", "w-32", "w-48", "w-36"] as const;

type ReplyTo = NonNullable<OFMessage["replyToMessage"]>;
const replyCards = new WeakMap<OFMessage, ReplyTo>();
function replyCard(found: OFMessage): ReplyTo {
  let card = replyCards.get(found);
  if (!card) {
    card = {
      id: found.id,
      text: found.text,
      fromUser: found.fromUser,
      createdAt: found.createdAt,
      mediaCount: found.mediaCount,
    };
    replyCards.set(found, card);
  }
  return card;
}

export type ThreadControlMarks = { thread: string; translate: string };

export interface MessageListProps {
  messages: OFMessage[];
  ownerUserId: number | string | null;
  accountId: string | null;
  fanId?: FanId | null;
  isLoading: boolean;
  isError: boolean;
  error?: Error | null;
  fetchSettled?: boolean;
  hasRealHistory?: boolean;
  hasOlder: boolean;
  loadingOlder: boolean;
  olderFailed?: boolean;
  headSettled?: boolean;
  onLoadOlder: () => void;
  onRetry?: (tempId: number, opts?: RetryOpts) => void;
  onDiscard?: (tempId: number) => void;
  onCancelScheduled?: (jobId: number) => void;
  onToggleLike?: (msg: OFMessage) => void;
  likeOff?: string;
  onQuoteReply?: (msg: OFMessage) => void;
  onTogglePin?: (msg: OFMessage) => void;
  pinOff?: string;
  onUnsend?: (msg: OFMessage) => void;
  onSaveAsScript?: (msg: OFMessage) => void;
  highlightId?: number | string | null;
  lastReadByPeerId?: number | null;
  attribution?: Record<string, AttributionEntry> | null;
  fanAvatar?: string | null;
  fanOnline?: boolean;
  creatorAvatar?: string | null;
  currentEmployeeName?: string | null;
  controlMarks?: ThreadControlMarks;
  translations?: ThreadTranslations;
  preview?: OFMessage | null;
}

const noopSubscribe = () => () => {};

function isFutureDay(iso: string, now: Date): boolean {
  const t = Date.parse(iso);
  return Number.isFinite(t) && t > now.getTime();
}

function LiveDateSeparator({ iso }: { iso: string }) {
  const snap = () => dateDividerLabel(iso, new Date());
  const now = new Date();
  const live = dateDividerLabel(iso, now) === "Today" || isFutureDay(iso, now);
  const label = useSyncExternalStore(live ? ageClock.subscribe : noopSubscribe, snap, snap);
  return <DateSeparator label={label} />;
}

function renderDateSep(key: string, iso: string, now: Date) {
  const label = dateDividerLabel(iso, now);
  return label === "Today" || isFutureDay(iso, now)
    ? <LiveDateSeparator key={key} iso={iso} />
    : <DateSeparator key={key} label={label} />;
}

export const MessageList = memo(function MessageList(props: MessageListProps) {
  const {
    messages, ownerUserId, accountId, fanId, isLoading, isError, error, fetchSettled = false, hasRealHistory = false,
    hasOlder, loadingOlder, olderFailed = false, headSettled = false, onLoadOlder, onDiscard, onCancelScheduled,
    onToggleLike, likeOff, onQuoteReply, onTogglePin, pinOff, onUnsend, onSaveAsScript,
    highlightId, lastReadByPeerId,
    attribution, currentEmployeeName, fanAvatar, fanOnline = false, creatorAvatar, translations, controlMarks, preview,
  } = props;

  const row = useAccountRow(accountId);
  const platform = row ? accountPlatform(row) : null;
  const textLock = useCanOrFallback(accountId, "locked_text");
  const loadErrorCopy = { platform, notFound: `This fan's ${platformRow(platform)?.label ?? "OnlyFans"} account no longer exists.` };
  const { on: translateOn, manual: translateAllowed } = useEffectiveTranslateMode(accountId);
  const [fanLanguage] = useFanLanguage(accountId, fanId ?? null);
  const [target] = useTranslateTarget();
  const [hideOriginal] = useHideOriginal();
  const [win, dispatchWin] = useReducer(threadWindowReducer, THREAD_WINDOW_INIT);
  const settle = { type: "settle", messages, headSettled, highlightId } as const;
  const settled = threadWindowReducer(win, settle);
  if (settled !== win) dispatchWin(settle);
  const start = windowStart(messages, settled.anchor);
  const shown = useMemo(() => (start > 0 ? messages.slice(start) : messages), [messages, start]);
  const moreAbove = start > 0 || hasOlder;
  const olderBusy = start === 0 && loadingOlder;
  const olderStuck = start === 0 && olderFailed;
  const loadOlder = () => (start > 0 ? dispatchWin({ type: "grow", messages }) : onLoadOlder());
  const dropFarRows = (c: HTMLElement) => {
    const shrink = { type: "shrink", messages } as const;
    const kept = threadWindowReducer(settled, shrink);
    if (kept === settled || highlightId != null) return;
    const first = c.querySelector(`[data-msg-id="${CSS.escape(String(messages[windowStart(messages, kept.anchor)].id))}"]`);
    if (first && rowClearsOlderSentinel(first, c) && !rowsAboveInUse(first, c, document.getSelection())) {
      dispatchWin(shrink);
    }
  };
  const localTranslations = useThreadTranslations(shown, ownerUserId, translateOn && !translations, accountId, fanId ?? null, fanLanguage, target);
  const translationCache = translations ?? localTranslations;
  const hasOutgoingMedia = useMemo(
    () => [preview, ...shown].some((m) => !!m?.media?.length && resolveSide(m, ownerUserId) === "right"),
    [shown, preview, ownerUserId],
  );
  const [rowChoices] = useState<RowChoices>(() => new Map());
  const mediaViews = useMediaViews(accountId, fanId ?? null, hasOutgoingMedia);

  const { containerRef, topSentinelRef, showJumpLatest, autoPinActive, jumpToLatest, jumpToMessage } =
    useThreadPin({
      messages: shown, hasOlder: moreAbove, loadingOlder: olderBusy, olderFailed: olderStuck, headSettled,
      onLoadOlder: loadOlder, onBottom: dropFarRows,
    });
  useEffect(() => {
    if (win.jump) jumpToMessage(win.jump.id);
  }, [win.jump, jumpToMessage]);
  const requestJump = useCallback((id: number | string) => dispatchWin({ type: "jump", id: String(id) }), []);

  const handlersRef = useRef(props);
  useLayoutEffect(() => { handlersRef.current = props; });
  const stable = useMemo(() => ({
    onRetry: (tempId: number, opts?: RetryOpts) => handlersRef.current.onRetry?.(tempId, opts),
    onDiscard: (tempId: number) => handlersRef.current.onDiscard?.(tempId),
    onCancelScheduled: (jobId: number) => handlersRef.current.onCancelScheduled?.(jobId),
    onToggleLike: (m: OFMessage) => handlersRef.current.onToggleLike?.(m),
    onQuoteReply: (m: OFMessage) => handlersRef.current.onQuoteReply?.(m),
    onTogglePin: (m: OFMessage) => handlersRef.current.onTogglePin?.(m),
    onUnsend: (m: OFMessage) => handlersRef.current.onUnsend?.(m),
    onSaveAsScript: (m: OFMessage) => handlersRef.current.onSaveAsScript?.(m),
  }), []);

  const eagerMediaIds = useMemo(
    () => pickEagerMediaIds(shown, ownerUserId),
    [shown, ownerUserId],
  );
  const eagerKey = [...eagerMediaIds].sort().join(",");
  const eagerSet = useMemo(() => new Set(eagerKey ? eagerKey.split(",") : []), [eagerKey]);
  const eagerFor = (m: OFMessage): Set<string> =>
    m.media?.some((x) => eagerSet.has(String(x.id))) ? eagerSet : NO_EAGER;

  // String keys: Fansly snowflake ids exceed 2^53, Number() would merge distinct ids and quote the wrong original.
  const byId = useMemo(() => {
    const m = new Map<string, OFMessage>();
    for (const msg of messages) {
      if (msg.id != null && String(msg.id) !== "") m.set(String(msg.id), msg);
    }
    return m;
  }, [messages]);

  useChatOpenSettle(accountId, fanId, chatOpenState({ hasRealHistory, count: messages.length, isLoading, isError, fetchSettled }), error);

  if (isLoading && messages.length === 0) {
    const out = !!preview && resolveSide(preview, ownerUserId) === "right";
    return (
      <div className={cn("flex-1 min-h-0 min-w-0 flex flex-col justify-end overflow-hidden", MP.messageList.body)}>
        <div role="status" aria-label="Loading messages" className="flex flex-col gap-3">
          {(preview ? LOADING_W.slice(0, 3) : LOADING_W).map((w, i) => (
            <Skeleton key={i} className={cn("h-9 rounded-2xl", w, i % 2 ? "self-end" : "self-start")} />
          ))}
        </div>
        {preview && (
          <Bubble
            preview
            msg={preview}
            replyTo={null}
            isOutgoing={out}
            isOptimisticOutgoing={false}
            accountId={accountId}
            fanId={fanId ?? null}
            ownerUserId={ownerUserId}
            onRetry={stable.onRetry}
            eagerMediaIds={NO_EAGER}
            target={target}
            hideOriginal={hideOriginal}
            fanLanguage={fanLanguage}
            threadTranslate={translateOn}
            threadTranslation={translateOn ? translationCache[out ? "right" : "left"].get(ofPlainText(preview.text)) : undefined}
            translateAllowed={false}
            runFirst
            runLast
            avatarUrl={(out ? creatorAvatar : fanAvatar) ?? null}
            fanOnline={fanOnline}
            textLock={textLock}
            mediaView={preview.media?.length ? mediaViews.media : mediaViews.plain}
          />
        )}
      </div>
    );
  }
  const threadErrorKind = isRateLimited(error) ? "rate-limited" : "error";
  // A failed refresh is fatal only with nothing cached; a deleted fan 404s every poll forever and blanking the thread loses the only copy.
  if (isError && messages.length === 0) {
    return (
      <div data-thread-error={threadErrorKind} className="flex-1 min-h-0 grid place-items-center p-8 text-center text-sm text-err">
        {describeLoadError(error, loadErrorCopy)}
      </div>
    );
  }
  if (messages.length === 0) {
    return (
      <div className={cn("flex-1 min-h-0 grid place-items-center text-center text-fg-dim", MP.messageList.meta, MP.ours.MessageList.empty)}>
        No messages yet
      </div>
    );
  }

  const rows = shown.map((m) => {
    const isOutgoing = resolveSide(m, ownerUserId) === "right";
    const isOptimisticOutgoing = (m._tempId ?? 0) < 0;
    const isRealOutgoing = isOutgoing && isValidFanId(m.id);
    // Optimistic and scheduled bubbles are not on OF yet: no seen tick.
    const seenByPeer =
      isRealOutgoing && lastReadByPeerId != null && compareFanIds(m.id, lastReadByPeerId) <= 0;
    const entry = isOutgoing || isOptimisticOutgoing ? attribution?.[String(m.id)] : undefined;
    const kindLabel = automationLabel(entry?.automation_kind);
    const employeeLabel = [entry?.display_name, kindLabel].filter(Boolean).join(" · ") || entry?.sender_name
      || (isOptimisticOutgoing ? currentEmployeeName : null);
    const unattributed = !!entry && isRealOutgoing && !employeeLabel;
    return { isOutgoing, isOptimisticOutgoing, isRealOutgoing, seenByPeer, employeeLabel, unattributed };
  });
  const runs = messageRuns(shown, ownerUserId, rows.map((r) => ({
    sentBy: r.employeeLabel ?? null,
    unattributed: r.unattributed,
    receipt: r.isRealOutgoing ? (r.seenByPeer ? "seen" : "delivered") : null,
  } satisfies RunLabel)));
  const withdrawn = withdrawnLines(messages, attribution)
    .filter((w) => w.before >= start)
    .map((w) => ({ ...w, before: w.before - start }));
  const withdrawnLine = (w: WithdrawnLine) => (
    <div key={`withdrawn-${w.id}`} role="note" data-withdrawn-id={w.id}
         className={cn(MP.ours.MessageList.withdrawn, "text-center text-fg-dim italic")}>
      {w.auto ? "Message withdrawn automatically" : "Message withdrawn"}
    </div>
  );
  const now = new Date();
  const withdrawnAt = (before: number, above: string | null | undefined) => {
    const nodes: ReactNode[] = [];
    for (const w of withdrawn.filter((x) => x.before === before)) {
      if (w.createdAt && (!above || localDateKey(above) !== localDateKey(w.createdAt))) {
        nodes.push(renderDateSep(`sep-w${w.id}`, w.createdAt, now));
      }
      if (w.createdAt) above = w.createdAt;
      nodes.push(withdrawnLine(w));
    }
    return { nodes, above };
  };
  const runFirst = new Set(runs.map((run) => run[0]));
  const runLast = new Set(runs.map((run) => run[run.length - 1]));

  return (
    <div className="flex-1 min-h-0 min-w-0 relative">
      {autoPinActive && !headSettled && (
        <div className={cn(MP.ours.MessageList.autoPin, "pointer-events-none absolute z-10",
                           "bg-[var(--inf-chip,var(--color-bg-elev-2))] text-[var(--inf-chip-text,var(--color-fg))]")}>
          ↓ Jumping to latest…
        </div>
      )}
      {showJumpLatest && (
        <button
          type="button"
          onClick={jumpToLatest}
          data-oi-control={controlMarks?.thread}
          className={cn(MP.ours.MessageList.latest, "absolute z-10 bg-accent text-[var(--inf-on-accent,var(--color-bg))] shadow-md hover:opacity-90")}
          title="Scroll to the latest message"
        >
          ↓ Latest
        </button>
      )}
    <div
      ref={containerRef}
      // Chrome scroll anchoring fights useThreadPin when media loads above the fold.
      style={{ overflowAnchor: "none" }}
      className={cn("h-full overflow-y-auto overflow-x-hidden overscroll-y-contain flex flex-col [contain:layout_paint_style]", MP.messageList.body)}
    >
      {isError && (
        <div
          role="status"
          data-thread-error={threadErrorKind}
          className={cn(MP.ours.MessageList.notice, "sticky z-20 bg-err-panel text-err",
                        "border-err/30")}
        >
          {describeLoadError(error, loadErrorCopy)}{" "}
          <span className="text-fg-dim">Showing the last messages we saved.</span>
        </div>
      )}
      <div ref={topSentinelRef} className="h-1 shrink-0" />
      {moreAbove ? (
        <div className="flex justify-center">
          <button
            type="button"
            onClick={() => { if (!olderBusy) loadOlder(); }}
            data-oi-control={controlMarks?.thread}
            disabled={olderBusy}
            className={cn(
              MP.messageList.loadOlder, "border-border bg-bg-elev-1/40",
              "text-fg-dim hover:text-fg hover:bg-bg-elev-1 transition-colors",
              olderBusy && "opacity-60 cursor-wait",
            )}
            title={olderStuck ? "Retry loading older messages" : "Load older messages"}
          >
            {olderBusy ? "Loading older…" : olderStuck ? "Couldn’t load older messages · Retry" : "↑ Load older messages"}
          </button>
        </div>
      ) : shown.length > 0 ? (
        <div className={cn(MP.ours.MessageList.start, "text-center text-fg-dim italic")}>
          Start of conversation.
        </div>
      ) : null}
      {shown.flatMap((m, i, all) => {
        const { isOutgoing, isOptimisticOutgoing, isRealOutgoing, seenByPeer, employeeLabel, unattributed } = rows[i];
        const lines = withdrawnAt(i, i > 0 ? all[i - 1].createdAt : null);
        const prevCreatedAt = lines.above;
        const showDateSep =
          !!m.createdAt && (
            !prevCreatedAt ||
            localDateKey(prevCreatedAt) !== localDateKey(m.createdAt)
          );
        let replyTo = m.replyToMessage ?? null;
        if (!replyTo && m.replyToMessageId) {
          const found = byId.get(String(m.replyToMessageId));
          if (found) replyTo = replyCard(found);
        }
        const threadTranslation: BubbleTranslation | null | undefined =
          translateOn && m.text ? translationCache[isOutgoing ? "right" : "left"].get(ofPlainText(m.text)) : undefined;
        const bubble = (
          <Bubble
            key={String(m.id)}
            msg={m}
            replyTo={replyTo}
            isOutgoing={isOutgoing}
            isOptimisticOutgoing={isOptimisticOutgoing}
            accountId={accountId}
            fanId={fanId ?? null}
            ownerUserId={ownerUserId}
            onRetry={stable.onRetry}
            onDiscard={onDiscard && stable.onDiscard}
            onCancelScheduled={onCancelScheduled && stable.onCancelScheduled}
            onToggleLike={onToggleLike && stable.onToggleLike}
            likeOff={likeOff}
            onQuoteReply={onQuoteReply && stable.onQuoteReply}
            onTogglePin={onTogglePin && stable.onTogglePin}
            pinOff={pinOff}
            onUnsend={onUnsend && stable.onUnsend}
            onSaveAsScript={onSaveAsScript && stable.onSaveAsScript}
            onJumpTo={requestJump}
            highlighted={highlightId != null && String(highlightId) === String(m.id)}
            isRealOutgoing={isRealOutgoing}
            seenByPeer={seenByPeer}
            eagerMediaIds={eagerFor(m)}
            employeeLabel={employeeLabel}
            unattributed={unattributed}
            target={target}
            hideOriginal={hideOriginal}
            fanLanguage={fanLanguage}
            threadTranslate={translateOn}
            threadTranslation={threadTranslation}
            translateAllowed={translateAllowed}
            runFirst={runFirst.has(m)}
            runLast={runLast.has(m)}
            avatarUrl={(isOutgoing || isOptimisticOutgoing ? creatorAvatar : fanAvatar) ?? null}
            fanOnline={fanOnline}
            textLock={textLock}
            controlMarks={controlMarks}
            mediaView={m.media?.length ? mediaViews.media : mediaViews.plain}
            rowChoices={rowChoices}
          />
        );
        if (!showDateSep) return [...lines.nodes, bubble];
        return [
          ...lines.nodes,
          renderDateSep(`sep-${m.id}`, m.createdAt!, now),
          bubble,
        ];
      })}
      {withdrawnAt(shown.length, shown.at(-1)?.createdAt).nodes}
    </div>
    </div>
  );
});
