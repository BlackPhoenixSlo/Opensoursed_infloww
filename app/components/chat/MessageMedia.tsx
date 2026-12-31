"use client";


import { useEffect, useMemo, useState } from "react";

import type { OFMedia, OFMessage } from "@/lib/relay";
import { proxyImage } from "@/lib/mediaUrl";
import { sameUserId, type FanId } from "@/lib/fanId";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { cn } from "@/lib/utils";
import { CHAT_THUMB_COMPACT_PX, CHAT_THUMB_NORMAL_PX, chatThumbUrl, thumbUrl } from "@/lib/ofMedia";
import { blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import { useCompactMedia } from "@/hooks/useCompactMedia";
import { useFanVaultHistory, type FanVaultEntry } from "@/hooks/useFanVaultHistory";
import { MediaTile } from "@/components/chat/MediaTile";
import { clipUrl, isVideoMedia, mediaCountLabel, VideoTileMarks } from "@/components/chat/MediaVideo";
import { usePricePlatform } from "@/hooks/usePricePlatform";
import { ppvPriceLabel } from "@/components/chat/PpvStatus";
import { MP } from "@/lib/messagesPro";
import { fmtDuration } from "@/lib/format";
import { inMediaWait, mediaProcessing, mediaWaitEndsAt } from "@/hooks/useMediaReadyRetry";
import { VoicePlayer, voiceUrl } from "./VoicePlayer";

const lightboxMod = lazyModule(() => import("./MessageMediaLightbox"));

export interface MediaView {
  blurCls: string;
  compactMedia: boolean;
  fanVaultByMedia?: Record<string, FanVaultEntry>;
  fanVaultReady: boolean;
}

type RowChoice = { translate?: boolean; expanded?: boolean };
export type RowChoices = Map<string, RowChoice>;

export function keepChoice(choices: RowChoices | undefined, id: OFMessage["id"], choice: RowChoice) {
  choices?.set(String(id), { ...choices.get(String(id)), ...choice });
}

export function useMediaViews(accountId: string | null, fanId: FanId | null, wantVault: boolean) {
  const [blurMode] = useBlurMode();
  const [compactMedia] = useCompactMedia();
  const blurCls = blurImageClass(blurMode);
  const fanVaultQ = useFanVaultHistory(accountId, fanId, wantVault && fanId != null);
  const fanVaultByMedia = fanVaultQ.data?.by_media;
  const fanVaultReady = fanVaultQ.isSuccess;
  const plain = useMemo<MediaView>(() => ({ blurCls, compactMedia, fanVaultReady: false }), [blurCls, compactMedia]);
  const media = useMemo<MediaView>(
    () => ({ blurCls, compactMedia, fanVaultByMedia, fanVaultReady }),
    [blurCls, compactMedia, fanVaultByMedia, fanVaultReady],
  );
  return { plain, media };
}

export function MediaStrip({ msg, locked, accountId, isOutgoing, eagerMediaIds, view, rowChoices }: {
  msg: OFMessage;
  locked: boolean;
  accountId: string | null;
  isOutgoing: boolean;
  eagerMediaIds: Set<string>;
  view: MediaView;
  rowChoices?: RowChoices;
}) {
  const platform = usePricePlatform(accountId);
  const items = msg.media ?? [];
  const waitEnds = mediaWaitEndsAt(msg);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const d = waitEnds - Date.now();
    if (!(d > 0)) return;
    const t = setTimeout(() => setNow(Date.now()), d);
    return () => clearTimeout(t);
  }, [waitEnds]);
  const { blurCls, compactMedia, fanVaultByMedia, fanVaultReady } = view;
  const isPPV = !!msg.price && msg.price > 0;
  const paid = isPPV && !!msg.isOpened;
  const previewIds = msg.previews ?? [];
  const refusedIds = msg._failedMediaIds ?? [];
  const priceLabel = msg.price != null ? ppvPriceLabel(msg.price, platform, msg) : "";
  const LOCKED_CAP = 2;
  const IMAGE_CAP = 3;
  const cap = locked ? LOCKED_CAP : IMAGE_CAP;
  const isRefused = (m: OFMedia) => refusedIds.some((r) => sameUserId(r, m.id));
  const refusedHere = items.filter(isRefused);
  const [expanded, setExpanded] = useState(() => rowChoices?.get(String(msg.id))?.expanded ?? false);
  function toggleExpanded(next: boolean) {
    keepChoice(rowChoices, msg.id, { expanded: next });
    setExpanded(next);
  }
  const isLocked = (m: OFMedia) => locked || (m.canView === false && !isOutgoing);
  const indexed = items.map((m, i) => [m, i] as const);
  const visible = expanded
    ? indexed
    // Slice by membership, not length: a tile OF refused always stays in the collapsed view.
    : indexed.filter(([m, i]) => i < cap || isRefused(m));
  const hiddenCount = items.length - visible.length;
  const [lightboxIdx, setLightboxIdx] = useState<number | null>(null);
  const lightbox = useLazyModule(lightboxMod, lightboxIdx != null);
  const preloadLightbox = () => preloadQuietly(lightboxMod);
  const fallbackBox = mediaTileBox(compactMedia, null, null);
  const countLabel = mediaCountLabel(items);
  return (
    <div className="mt-2">
      {countLabel && <div className={cn(MP.ours.MessageList.mediaCount, "opacity-70")}>{countLabel}</div>}
      <div className="flex flex-wrap gap-1.5">
        {visible.map(([m, i]) => {
          const isVideo = isVideoMedia(m);
          const rawThumb = thumbUrl(m);
          const box = mediaTileBox(compactMedia, m.width, m.height);
          const thumb = chatThumbUrl(rawThumb, accountId, compactMedia);
          const clip = isVideo ? clipUrl(m) : null;
          const fullRaw = clip || m.files?.source?.url || rawThumb;
          const full = proxyImage(fullRaw, accountId);
          const fanEntry = m.id != null ? fanVaultByMedia?.[String(m.id)] : undefined;
          const inPreviews = previewIds.some((pv) => sameUserId(pv, m.id));
          const wasBought = isPPV ? paid && !inPreviews : fanVaultReady && fanEntry?.was_purchased === true;
          const showBadge = isOutgoing && (wasBought || isPPV);
          const badge = (
            showBadge ? (
              <div
                className={cn(
                  MP.ours.MessageList.tileBadge, "absolute text-white shadow z-10 pointer-events-none",
                  wasBought
                    ? "bg-ok"
                    : inPreviews ? "bg-[var(--inf-offline,var(--color-fg-dim))]" : "bg-err",
                )}
                title={
                  wasBought
                    ? "BOUGHT — this fan has purchased this item"
                    : inPreviews
                      ? "Free preview — sent unlocked"
                      : "PPV-locked — fan hasn't unlocked this tile"
                }
              >
                {wasBought ? "BOUGHT" : inPreviews ? "FREE" : priceLabel || "PPV"}
              </div>
            ) : null
          );
          const wasRefused = isRefused(m);
          // Fansly locked media reports price=0 but canView=false; outgoing exempt as Bubble does.
          const mLocked = isLocked(m);
          const overlays = (
            <>
              {badge}
              {isVideo && <VideoTileMarks media={m} glyph={!mLocked} duration={!wasRefused} />}
              {wasRefused && (
                <>
                  <div className="absolute inset-0 rounded-md border-2 border-err pointer-events-none z-10" />
                  <div
                    className={cn(MP.ours.MessageList.refusedBar, "absolute bg-err/85 text-white text-center z-10 pointer-events-none")}
                    title="This attachment was refused — remove it and the rest of the bundle sends"
                  >
                    REMOVE
                  </div>
                </>
              )}
            </>
          );
          if (mLocked) {
            return (
              <div
                key={m.id ?? i}
                style={{ width: box.w, height: box.h }}
                className={cn(MP.ours.MessageList.lockedTile, "relative flex-none bg-black/30 grid place-items-center text-warn border-warn/30 overflow-hidden")}
              >
                {overlays}
                🔒
              </div>
            );
          }
          if (m.type === "audio") {
            const voiceLen = fmtDuration(m.duration ?? m.files?.full?.duration);
            return (
              <div
                key={m.id ?? i}
                data-testid="message-audio"
                className="relative flex-none flex w-72 max-w-full items-center gap-2 rounded-md bg-black/20 px-2 py-2"
              >
                {overlays}
                <span aria-hidden>🎤</span>
                <VoicePlayer url={voiceUrl(m)} accountId={accountId} className="h-9 min-w-0 flex-1"
                             processing={mediaProcessing(m) && inMediaWait(msg, now) && now < waitEnds} />
                {voiceLen && <span data-testid="voice-duration" className="text-xs tabular-nums opacity-80">{voiceLen}</span>}
              </div>
            );
          }
          if (!thumb && !clip) {
            return (
              <div
                key={m.id ?? i}
                style={{ width: box.w, height: box.h }}
                className={cn(MP.ours.MessageList.pendingTile, "relative flex-none bg-bg/30 grid place-items-center text-center opacity-70 overflow-hidden")}
              >
                {overlays}
                …
              </div>
            );
          }
          const isEager = m.id != null && eagerMediaIds.has(String(m.id));
          return (
            <a
              key={m.id ?? i}
              href={full || thumb}
              target="_blank"
              rel="noreferrer"
              onPointerEnter={preloadLightbox}
              onFocus={preloadLightbox}
              onPointerDown={preloadLightbox}
              onClick={(e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
                e.preventDefault();
                setLightboxIdx(i);
              }}
              style={{ width: box.w, height: box.h }}
              className="relative block flex-none overflow-hidden rounded-md bg-black/20 cursor-zoom-in"
            >
              {overlays}
              {thumb && (
                <MediaTile
                  proxiedUrl={thumb}
                  eager={isEager}
                  alt=""
                  className={cn("rounded-md border border-black/10 object-contain", blurCls)}
                />
              )}
            </a>
          );
        })}
        {hiddenCount > 0 && (
          <button
            type="button"
            onClick={() => toggleExpanded(true)}
            title={`Show ${hiddenCount} more`}
            style={{ width: fallbackBox.w, height: fallbackBox.h }}
            className="flex-none rounded-md border border-border bg-bg-elev-1 hover:bg-bg-elev-2 text-xs text-fg-dim flex items-center justify-center gap-1"
          >
            +{hiddenCount}
          </button>
        )}
      </div>
      {refusedHere.length > 0 && (
        <div
          className={cn(MP.ours.MessageList.refusedCount, "inline-block bg-err/85 text-white")}
          title="These exact attachments were refused — drop them and re-send; a plain retry sends the same bundle."
        >
          remove {refusedHere.length} of {items.length}
        </div>
      )}
      {expanded && items.length > cap && (
        <button
          type="button"
          onClick={() => toggleExpanded(false)}
          className={cn(MP.ours.MessageList.showLess, "w-full border-border bg-bg-elev-1 hover:bg-bg-elev-2 text-fg-dim")}
        >
          show less
        </button>
      )}
      {lightboxIdx != null && items[lightboxIdx] && lightbox && (
        <lightbox.MediaLightbox
          items={items}
          accountId={accountId}
          index={lightboxIdx}
          locked={isLocked(items[lightboxIdx])}
          onClose={() => setLightboxIdx(null)}
          onIndex={setLightboxIdx}
        />
      )}
    </div>
  );
}

export function mediaTileBox(
  compact: boolean,
  _width?: number | null,
  _height?: number | null,
): { w: number; h: number } {
  // Fixed square: OF dims arrive late, so any dim-derived box would resize on load.
  const side = compact ? CHAT_THUMB_COMPACT_PX : CHAT_THUMB_NORMAL_PX;
  return { w: side, h: side };
}
