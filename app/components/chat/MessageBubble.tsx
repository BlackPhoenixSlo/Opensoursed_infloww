"use client";


import { memo, useEffect, useMemo, useRef, useState } from "react";
import { User } from "lucide-react";

import type { OFMessage } from "@/lib/relay";
import { type FanId } from "@/lib/fanId";
import type { RetryOpts } from "@/lib/sendStash";
import { cn } from "@/lib/utils";
import { sendPerfPainted } from "@/lib/sendPerf";
import { afterPaint } from "@/hooks/useVisibleWait";
import { retryTranslation, useTranslations, type BubbleTranslation } from "@/hooks/useTranslations";
import { languageName } from "@/lib/fanLanguage";
import { scriptDraftHasContent } from "@/lib/messageScripts";
import { BubbleStatusRow, BubbleTimeRow, timeRowShows } from "@/components/chat/BubbleMeta";
import { BubbleActions } from "@/components/chat/BubbleActions";
import { PPV_BORDER, PPV_FILL, PPV_TEXT, PpvStatusLine, tipLabel } from "@/components/chat/PpvStatus";
import { MP } from "@/lib/messagesPro";
import { ofPlainText } from "@/lib/ofRichText";
import { useAccountPlatform } from "@/hooks/useCan";
import { usePricePlatform } from "@/hooks/usePricePlatform";
import { copyPlatformName } from "@/lib/platform";
import { ChatGif } from "./ChatGif";
import { keepChoice, MediaStrip, type MediaView, type RowChoices } from "./MessageMedia";
import { OnlineDot } from "./OnlineDot";
import { bubbleTranslationView, translationHintForSide } from "./bubbleTranslationView";
import { QuoteCard, TranslatableText } from "./messageListParts";
import type { ThreadControlMarks } from "./MessageList";

export const Bubble = memo(function Bubble({
  msg, replyTo, isOutgoing, isOptimisticOutgoing, accountId, fanId, ownerUserId,
  onRetry, onDiscard, onCancelScheduled,
  onToggleLike, likeOff, onQuoteReply, onTogglePin, pinOff, onUnsend, onSaveAsScript, onJumpTo,
  highlighted, isRealOutgoing, seenByPeer,
  target, hideOriginal, fanLanguage,
  eagerMediaIds, employeeLabel, unattributed, threadTranslate, threadTranslation, translateAllowed, runFirst, runLast, avatarUrl, fanOnline,
  controlMarks, textLock = true, preview = false, mediaView, rowChoices,
}: {
  msg: OFMessage;
  replyTo: OFMessage["replyToMessage"] | null;
  isOutgoing: boolean;
  isOptimisticOutgoing: boolean;
  accountId: string | null;
  fanId: FanId | null;
  ownerUserId: number | string | null;
  onRetry: (tempId: number, opts?: RetryOpts) => void;
  onDiscard?: (tempId: number) => void;
  onCancelScheduled?: (tempId: number) => void;
  onToggleLike?: (msg: OFMessage) => void;
  likeOff?: string;
  onQuoteReply?: (msg: OFMessage) => void;
  onTogglePin?: (msg: OFMessage) => void;
  pinOff?: string;
  onUnsend?: (msg: OFMessage) => void;
  onSaveAsScript?: (msg: OFMessage) => void;
  onJumpTo?: (messageId: number | string) => void;
  highlighted?: boolean;
  isRealOutgoing?: boolean;
  seenByPeer?: boolean;
  eagerMediaIds: Set<string>;
  employeeLabel?: string | null;
  unattributed?: boolean;
  target: string;
  hideOriginal: boolean;
  fanLanguage: string | null;
  threadTranslate: boolean;
  threadTranslation?: BubbleTranslation | null;
  translateAllowed: boolean;
  runFirst: boolean;
  runLast: boolean;
  avatarUrl: string | null;
  fanOnline: boolean;
  controlMarks?: ThreadControlMarks;
  textLock?: boolean;
  preview?: boolean;
  mediaView: MediaView;
  rowChoices?: RowChoices;
}) {
  const pricePlatform = usePricePlatform(accountId);
  const side = isOutgoing || isOptimisticOutgoing ? "right" : "left";
  const bubbleRef = useRef<HTMLDivElement | null>(null);
  const [ownTranslate, setOwnTranslate] = useState<boolean | null>(() => rowChoices?.get(String(msg.id))?.translate ?? null);
  const strippedText = msg.text && (translateAllowed || threadTranslate) ? ofPlainText(msg.text) : "";
  const own = translateAllowed ? ownTranslate : null;
  const ownTexts = useMemo(() => (own && strippedText ? [strippedText] : []), [own, strippedText]);
  const hint = translationHintForSide(side, fanLanguage);
  const translationCache = useTranslations(ownTexts, own === true, accountId, hint, fanId, target, true);
  const requested = own ?? threadTranslate;
  const entry = own === true ? translationCache.get(strippedText) : threadTranslation;
  const translation = bubbleTranslationView(requested, strippedText, entry, target);
  function toggleTranslate(next: boolean) {
    if (next) retryTranslation(strippedText, accountId, hint, fanId, target, true);
    keepChoice(rowChoices, msg.id, { translate: next });
    setOwnTranslate(next);
  }
  useEffect(() => {
    if (!highlighted) return;
    const id = setTimeout(() => {
      bubbleRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 50);
    return () => clearTimeout(id);
  }, [highlighted]);

  const failed = !!msg._failed;
  const pending = !!msg._pending && !failed;
  const tempId = msg._tempId;
  useEffect(() => {
    if (pending && tempId != null) afterPaint(() => sendPerfPainted(tempId));
  }, [pending, tempId]);
  const scheduled = !!msg._isFutureScheduled;
  const provisional = preview || !!msg._head;
  // OF only lets you like the other party's messages.
  const canLike = (!!onToggleLike || !!likeOff) && !isOutgoing && !isOptimisticOutgoing && !scheduled && !provisional;
  const canReply = !!onQuoteReply && !scheduled && !failed && !pending && !provisional;
  const numericIdForPin = typeof msg.id === "number" ? msg.id : Number(msg.id);
  const canPin = (!!onTogglePin || !!pinOff) && !scheduled && !failed && !pending && !provisional
    && Number.isFinite(numericIdForPin) && numericIdForPin > 0;
  // OF enforces the ~24h unsend window upstream; a 4xx is surfaced, not gated here.
  const canUnsend = !!onUnsend && (isOutgoing || isOptimisticOutgoing)
    && !scheduled && !failed && !pending && !provisional
    && Number.isFinite(numericIdForPin) && numericIdForPin > 0;

  function onBubbleDoubleClick() {
    if (!canLike || likeOff) return;
    onToggleLike?.(msg);
  }

  const isPPV = !!msg.price && msg.price > 0;
  // Ledger is_paid lands minutes before OF's isOpened echoes back.
  const unlocked = isPPV && (!!msg.isOpened || !!msg.isPaid);
  const unpaid = isPPV && !unlocked;
  const ours = isOutgoing || isOptimisticOutgoing;
  const locked = unpaid && !ours;

  const timeRow = {
    side, createdAt: msg.createdAt, scheduled, employeeLabel, unattributed,
    receipt: isRealOutgoing && !pending && !failed ? (seenByPeer ? "seen" : "delivered") : null,
  } as const;
  const timeRoom = runLast && timeRowShows(timeRow) ? MP.messageList.timeRoom : undefined;

  const actions = !provisional && !pending && !failed && !scheduled && (
    <BubbleActions
      msg={msg} side={side} platform={pricePlatform}
      canPin={canPin} canReply={canReply} canLike={canLike} canUnsend={canUnsend}
      onTogglePin={onTogglePin} pinOff={pinOff} onQuoteReply={onQuoteReply} onToggleLike={onToggleLike} likeOff={likeOff}
      onUnsend={onUnsend}
      onSaveAsScript={ours && scriptDraftHasContent(msg) ? onSaveAsScript : undefined}
      details={ours && !controlMarks ? { sentBy: employeeLabel ?? null, receipt: timeRow.receipt, unlocked } : undefined}
      translation={translation}
      onToggleTranslate={strippedText && translateAllowed && translation.kind !== "same" ? toggleTranslate : undefined}
      translateTo={languageName(target)}
      translateMark={controlMarks?.translate}
      className={timeRoom}
    />
  );

  const avatarSide = side === "right" ? MP.messageList.avatarOut : MP.messageList.avatarIn;
  const avatar = runLast ? (
    <div
      data-msg-avatar={side === "right" ? "creator" : "fan"}
      className={cn(
        MP.messageList.avatar, avatarSide, "shrink-0 self-end grid place-items-center",
        side === "right"
          ? "overflow-hidden bg-[var(--inf-creator-avatar,var(--color-bg-elev-2))] text-white [html[data-theme=light]_&]:text-fg"
          : cn("relative bg-[var(--inf-fan-avatar,var(--color-bg-elev-1))]", timeRoom),
      )}
    >
      {avatarUrl ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={avatarUrl} alt="" loading="lazy" className="size-full object-cover rounded-[inherit]" />
      ) : side === "right" ? (
        <User aria-hidden className={MP.messageList.avatarGlyph} />
      ) : null}
      {side === "left" && <OnlineDot online={fanOnline} />}
    </div>
  ) : (
    <div aria-hidden="true" className={cn(MP.messageList.avatar, avatarSide, "shrink-0")} />
  );

  return (
    <div
      ref={bubbleRef}
      className={cn(
        "flex group relative",
        side === "right" ? "justify-end" : "justify-start",
        !runFirst && MP.messageList.runGap,
        highlighted && cn(MP.ours.MessageList.highlight, "ring-2 ring-info/60 transition-shadow"),
      )}
    >
      {side === "left" && avatar}
      {side === "right" && actions}
      <div className={cn("flex flex-col relative min-w-0", MP.messageList.bubbleColumn, MP.ours.MessageList.column)}>
        <div
          onDoubleClick={onBubbleDoubleClick}
          data-msg-id={provisional ? undefined : String(msg.id)}
          data-preview-msg-id={provisional ? String(msg.id) : undefined}
          className={cn(
            "relative whitespace-pre-wrap break-words",
            isPPV
              ? cn("flex flex-col", PPV_BORDER, MP.messageList.ppv)
              : cn(MP.messageList.bubble, side === "right" ? MP.messageList.bubbleTailOut : MP.messageList.bubbleTailIn),
            side === "right"
              ? (isPPV ? cn(PPV_FILL, PPV_TEXT) : "bg-accent text-white")
              : "bg-[var(--inf-bubble-in,var(--color-bg-elev-1))] text-fg",
            msg.isTip && cn("!bg-info/15 !text-info !border-info/40", MP.ours.MessageList.tipBorder),
            failed && "ring-1 ring-err/60",
            pending && !scheduled && "opacity-90",
            scheduled && side === "right" &&
              cn("!bg-accent/10 !text-accent border-dashed border-accent/50", MP.ours.MessageList.scheduledBorder),
            canLike && "cursor-default select-text",
          )}
        >
          {replyTo && (
            <QuoteCard
              replyTo={replyTo}
              side={side}
              ownerUserId={ownerUserId}
              onClick={() => onJumpTo?.(replyTo.id)}
              control={controlMarks?.thread}
            />
          )}
          {msg.text && (
            <TranslatableText
              raw={msg.text} translation={translation} hideOriginal={hideOriginal} side={side}
              textClassName={isPPV ? MP.messageList.ppvTitle : undefined}
              lead={(isOutgoing || isOptimisticOutgoing) && isPPV && textLock && (
                <span
                  className={cn(
                    MP.ours.MessageList.textBadge, "text-white shadow self-center",
                    msg.lockedText ? "bg-err" : "bg-[var(--inf-offline,var(--color-fg-dim))]",
                  )}
                  title={msg.lockedText ? "Text locked — fan must pay to read" : "Text was sent unlocked"}
                >
                  {msg.lockedText ? "PAID" : "FREE"}
                </span>
              )}
            />
          )}
          {msg.isTip && !msg.text && <span>{tipLabel(msg.tipAmount, pricePlatform, msg)}</span>}
          {msg.media?.length ? <MediaStrip msg={msg} locked={locked} accountId={accountId} isOutgoing={ours} eagerMediaIds={eagerMediaIds} view={mediaView} rowChoices={rowChoices} /> : null}
          {isPPV && <PpvStatusLine price={msg.price!} paid={unlocked} platform={pricePlatform} row={msg} />}
          {/* Render what OF STORED (releaseForms), never what we asked for: userTags silently disagreed. */}
          {msg.releaseForms?.length ? <ReleaseFormTags forms={msg.releaseForms} accountId={accountId} /> : null}
          {msg.giphyId ? (
            <ChatGif
              giphyId={msg.giphyId}
              control={controlMarks?.thread}
              className={cn(
                MP.ours.MessageList.gif,
                mediaView.compactMedia ? MP.ours.MessageList.gifWidthCompact : MP.ours.MessageList.gifWidth,
              )}
            />
          ) : null}
          {msg.isLiked && (
            <span
              className={cn(
                "absolute", MP.ours.MessageList.heart,
                side === "right" ? MP.ours.MessageList.stickerOut : MP.ours.MessageList.stickerIn,
              )}
              title="Liked"
              aria-label="Liked"
            >
              <span className="inline-grid place-items-center w-4 h-4 rounded-full bg-panel border border-border text-err">
                ♥
              </span>
            </span>
          )}
          {msg.isPinned && (
            <span
              className={cn(
                "absolute", MP.ours.MessageList.pinSticker,
                side === "right" ? MP.ours.MessageList.stickerOut : MP.ours.MessageList.stickerIn,
              )}
              title="Pinned to chat"
              aria-label="Pinned"
            >
              <span className="inline-grid place-items-center w-4 h-4 rounded-full bg-panel border border-border text-[var(--inf-accent-text,var(--color-accent))]">
                📌
              </span>
            </span>
          )}
        </div>
        {runLast && <BubbleTimeRow {...timeRow} />}
        <BubbleStatusRow msg={msg} side={side} scheduled={scheduled} pending={pending} failed={failed}
                         onRetry={onRetry} onDiscard={onDiscard} onCancelScheduled={onCancelScheduled} />
      </div>
      {side === "left" && actions}
      {side === "right" && avatar}
    </div>
  );
});

export const releaseTagTitle = (platform: string, name: string) => `Tagged on ${platform} — ${name} (release form)`;

function ReleaseFormTags({ forms, accountId }: {
  forms: NonNullable<OFMessage["releaseForms"]>; accountId: string | null;
}) {
  const platform = copyPlatformName(useAccountPlatform(accountId));
  return (
    <div className="mt-1 flex flex-wrap gap-1">
      {forms.map((rf) => (
        <span
          key={rf.id}
          className={cn(MP.ours.MessageList.releaseTag, "inline-flex items-center bg-black/15")}
          title={releaseTagTitle(platform, String(rf.name || rf.id))}
        >
          <span aria-hidden>🏷</span>
          {rf.name || `#${rf.id}`}
        </span>
      ))}
    </div>
  );
}
