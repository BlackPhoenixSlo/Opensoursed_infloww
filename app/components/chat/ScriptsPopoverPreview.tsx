"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ChevronLeft, ChevronRight, StickyNote, X } from "lucide-react";

import { OfRichText } from "@/components/chat/OfRichText";
import { useInflowwPalette } from "@/components/chat/InflowwPalette";
import { blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import { usePortalOwner } from "@/hooks/usePopupDismiss";
import { usePricePlatform } from "@/hooks/usePricePlatform";
import { useStillLadder } from "@/hooks/useStillLadder";
import { priceText } from "@/lib/platformCurrency";
import { mirrorFullSrc, mirrorThumbSrc, proxyImage, proxyMediaThumb } from "@/lib/mediaUrl";
import type { FanSentScript, VaultMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { progressiveVideoSrc } from "@/lib/vaultVideoSrc";
import { clampPreviewCoords, OVERLAY_Z, sentBadge, type HoverPreview, type PreviewCoords } from "./scriptsPopoverState";

const PREVIEW_MAX_WIDTH = 480;
const PREVIEW_EST_HEIGHT = 260;
const EMPTY_REF: React.RefObject<HTMLElement | null> = { current: null };

function sameCoords(a: PreviewCoords | null, b: PreviewCoords | null): boolean {
  return a === b || (a !== null && b !== null && a.top === b.top && a.left === b.left && a.width === b.width);
}

function PreviewThumb({
  media, accountId, index, blurClass, onOpen,
}: {
  media: VaultMedia;
  accountId: string | null;
  index: number;
  blurClass: string;
  onOpen: (index: number) => void;
}) {
  const fallback = media.type === "audio" ? "" : proxyMediaThumb(media, accountId, media.id);
  const primary = media.type === "audio" ? "" : (accountId ? mirrorThumbSrc(accountId, media.id, true) : fallback);
  const still = useStillLadder([primary, fallback]);
  return (
    <button
      type="button"
      data-preview-media-id={media.id}
      aria-label={`Preview ${media.type || "media"} ${index + 1}`}
      onClick={(e) => {
        e.stopPropagation();
        onOpen(index);
      }}
      className="relative w-14 h-14 shrink-0 rounded border border-border overflow-hidden bg-bg-elev-1 cursor-zoom-in hover:border-accent focus-visible:outline-2 focus-visible:outline-accent"
    >
      {still.src ? (
        <img src={still.src} alt="" loading="lazy" decoding="async" onError={still.onError}
          className={cn("w-full h-full object-cover", blurClass)} />
      ) : (
        <span className="w-full h-full grid place-items-center text-[10px] text-fg-dim">{media.type ?? "?"}</span>
      )}
      {still.src && media.type === "video" && (
        <span aria-hidden className="pointer-events-none absolute inset-0 grid place-items-center bg-black/35 text-white text-sm leading-none">▶</span>
      )}
    </button>
  );
}

export function ScriptHoverPreview({
  preview, accountId, fanSent, now, previewRef, ownerRef, onKeepOpen, onLeave, onOpenMedia,
}: {
  preview: HoverPreview;
  accountId: string | null;
  fanSent: FanSentScript | undefined;
  now: number;
  previewRef: React.RefObject<HTMLDivElement | null>;
  ownerRef?: React.RefObject<HTMLElement | null>;
  onKeepOpen: () => void;
  onLeave: (relatedTarget: EventTarget | null) => void;
  onOpenMedia: (media: readonly VaultMedia[], index: number) => void;
}) {
  const palette = useInflowwPalette();
  const platform = usePricePlatform(accountId);
  const [blur] = useBlurMode();
  const blurClass = blurImageClass(blur);
  const [coords, setCoords] = useState<PreviewCoords | null>(() =>
    clampPreviewCoords(
      preview.anchor,
      { width: PREVIEW_MAX_WIDTH, height: PREVIEW_EST_HEIGHT },
      { width: window.innerWidth, height: window.innerHeight },
    ));
  usePortalOwner(previewRef, ownerRef ?? EMPTY_REF, !!ownerRef && coords !== null);
  const mounted = coords !== null;
  useLayoutEffect(() => {
    const viewport = { width: window.innerWidth, height: window.innerHeight };
    const slot = clampPreviewCoords(
      preview.anchor,
      { width: PREVIEW_MAX_WIDTH, height: PREVIEW_EST_HEIGHT },
      viewport,
    );
    if (!slot) {
      setCoords((prev) => (prev === null ? prev : null));
      return;
    }
    const el = previewRef.current;
    if (!el) {
      setCoords((prev) => (sameCoords(prev, slot) ? prev : slot));
      return;
    }
    el.style.maxWidth = `${slot.width}px`;
    const measuredW = Math.ceil(el.getBoundingClientRect().width) || el.offsetWidth;
    const width = measuredW > 0 ? Math.min(measuredW, slot.width) : slot.width;
    const height = el.offsetHeight || PREVIEW_EST_HEIGHT;
    const next = clampPreviewCoords(preview.anchor, { width, height }, viewport);
    if (next) el.style.maxWidth = `${next.width}px`;
    setCoords((prev) => (sameCoords(prev, next) ? prev : next));
  }, [preview, previewRef, mounted]);

  if (!coords) return null;

  const { pick: t, reply: r, label } = preview.row;
  const sent = fanSent ? sentBadge(fanSent, now, platform) : null;
  const title = t.title || (label ? `Step ${label}` : null);
  return createPortal(
    <div
      ref={previewRef}
      role="tooltip"
      aria-label="Script preview"
      data-testid="script-hover-preview"
      style={{ ...palette, top: coords.top, left: coords.left, maxWidth: coords.width }}
      onMouseEnter={onKeepOpen}
      onMouseLeave={(e) => onLeave(e.relatedTarget)}
      onBlur={(e) => onLeave(e.relatedTarget)}
      className={cn("hidden md:block fixed w-max max-w-[480px] rounded-lg border border-border bg-bg p-3 shadow-xl text-fg", OVERLAY_Z.preview)}
    >
      {title && <div className="mb-1.5 text-xs font-semibold text-fg truncate">{title}</div>}
      <div data-testid="script-preview-text" className="max-h-[140px] overflow-y-auto pr-1">
        <OfRichText as="p" raw={t.displayText} className="text-sm whitespace-pre-wrap break-words" />
      </div>
      {(t.price > 0 || sent) && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
          {t.price > 0 && (
            <span aria-label="Price" className="px-1.5 py-0.5 rounded bg-warn/15 text-warn font-medium">
              {priceText(platform, Math.round(t.price * 100))}
            </span>
          )}
          {sent && (
            <span data-fan-sent={sent.tone} title={sent.title}
              className={cn("px-1.5 py-0.5 rounded", sent.tone === "ok" ? "bg-ok/15 text-ok" : "bg-bg-elev-1 text-fg-dim")}>
              {sent.text}
            </span>
          )}
        </div>
      )}
      {r?.notes && (
        <div aria-label="Internal notes" className="mt-2 flex items-start gap-1.5 text-xs text-fg-dim">
          <StickyNote size={12} aria-hidden className="mt-0.5 shrink-0" />
          <span className="break-words">{r.notes}</span>
        </div>
      )}
      {t.media.length > 0 && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          {t.media.map((m, i) => (
            <PreviewThumb
              key={`${m.id}:${i}`}
              media={m}
              accountId={accountId}
              index={i}
              blurClass={blurClass}
              onOpen={(idx) => onOpenMedia(t.media, idx)}
            />
          ))}
        </div>
      )}
    </div>,
    document.body,
  );
}

export function ScriptMediaLightbox({
  media, index, accountId, ownerRef, onIndex, onClose,
}: {
  media: readonly VaultMedia[];
  index: number;
  accountId: string | null;
  ownerRef?: React.RefObject<HTMLElement | null>;
  onIndex: (next: number) => void;
  onClose: () => void;
}) {
  const palette = useInflowwPalette();
  const backdropRef = useRef<HTMLDivElement>(null);
  const count = media.length;
  const m = media[index];
  usePortalOwner(backdropRef, ownerRef ?? EMPTY_REF, !!ownerRef && !!m);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      } else if (count > 1 && e.key === "ArrowLeft") {
        e.preventDefault();
        e.stopPropagation();
        onIndex((index - 1 + count) % count);
      } else if (count > 1 && e.key === "ArrowRight") {
        e.preventDefault();
        e.stopPropagation();
        onIndex((index + 1) % count);
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [count, index, onClose, onIndex]);

  const rawVideo = m?.type === "video" ? progressiveVideoSrc(m) : null;
  const videoSrc = rawVideo ? proxyImage(rawVideo, accountId, m.id > 0 ? m.id : null) : null;
  const directFull = m
    ? proxyImage(m.files?.full?.url || m.files?.preview?.url || m.files?.thumb?.url, accountId, m.id > 0 ? m.id : null)
    : null;
  const fallbackThumb = m ? proxyMediaThumb(m, accountId, m.id) : null;
  const still = useStillLadder([
    m && accountId && m.id > 0 ? mirrorFullSrc(accountId, m.id) : null,
    directFull,
    m && accountId && m.id > 0 ? mirrorThumbSrc(accountId, m.id, true) : null,
    fallbackThumb,
  ]);

  if (!m) return null;

  return createPortal(
    <div
      ref={backdropRef}
      role="dialog"
      aria-modal="true"
      aria-label="Media preview"
      data-testid="script-media-lightbox"
      style={palette}
      onClick={onClose}
      className={cn("fixed inset-0 bg-black/90 flex items-center justify-center p-4", OVERLAY_Z.lightbox)}
    >
      <button
        type="button"
        aria-label="Close media preview"
        onClick={(e) => {
          e.stopPropagation();
          onClose();
        }}
        className="absolute top-4 right-4 z-10 w-10 h-10 grid place-items-center rounded-full bg-white/10 hover:bg-white/20 text-white"
      >
        <X size={20} aria-hidden />
      </button>
      {count > 1 && (
        <>
          <button
            type="button"
            aria-label="Previous media"
            onClick={(e) => {
              e.stopPropagation();
              onIndex((index - 1 + count) % count);
            }}
            className="absolute left-3 top-1/2 -translate-y-1/2 z-10 w-11 h-11 grid place-items-center rounded-full bg-white/10 hover:bg-white/20 text-white"
          >
            <ChevronLeft size={24} aria-hidden />
          </button>
          <button
            type="button"
            aria-label="Next media"
            onClick={(e) => {
              e.stopPropagation();
              onIndex((index + 1) % count);
            }}
            className="absolute right-3 top-1/2 -translate-y-1/2 z-10 w-11 h-11 grid place-items-center rounded-full bg-white/10 hover:bg-white/20 text-white"
          >
            <ChevronRight size={24} aria-hidden />
          </button>
          <div className="absolute bottom-4 left-1/2 -translate-x-1/2 z-10 rounded-full bg-black/50 px-3 py-1 text-xs text-white/85 tabular-nums">
            {index + 1} / {count}
          </div>
        </>
      )}
      <div className="relative max-w-[85vw] max-h-[85dvh] flex items-center justify-center" onClick={(e) => e.stopPropagation()}>
        {videoSrc ? (
          <video
            key={m.id}
            src={videoSrc}
            poster={still.src || undefined}
            controls
            playsInline
            autoPlay
            className="max-w-[85vw] max-h-[85dvh] rounded bg-black object-contain"
          />
        ) : still.src ? (
          <img
            src={still.src}
            alt=""
            onError={still.onError}
            className="max-w-[85vw] max-h-[85dvh] object-contain rounded shadow-2xl"
          />
        ) : (
          <p className="text-sm text-white/75">No preview available for this media.</p>
        )}
      </div>
    </div>,
    document.body,
  );
}
