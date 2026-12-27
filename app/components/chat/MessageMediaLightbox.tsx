"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { useInflowwPalette } from "@/components/chat/InflowwPalette";
import { isVideoMedia } from "@/components/chat/MediaVideo";
import { ViewerVideo } from "@/components/chat/ViewerVideo";
import { useModalFocus } from "@/components/ui/ifModal";
import { useBodyScrollLock } from "@/hooks/useBodyScrollLock";
import { proxyImage } from "@/lib/mediaUrl";
import { MP } from "@/lib/messagesPro";
import type { OFMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { VoicePlayer, voiceUrl } from "./VoicePlayer";

export function MediaLightbox({
  items,
  accountId,
  index,
  locked,
  onClose,
  onIndex,
}: {
  items: OFMedia[];
  accountId: string | null;
  index: number;
  locked: boolean;
  onClose: () => void;
  onIndex: (next: number) => void;
}) {
  const count = items.length;
  const m = items[index];
  const isAudio = m?.type === "audio";
  const fullRaw = locked || isAudio ? null : m?.files?.source?.url || m?.files?.thumb?.url || m?.url || null;
  const full = proxyImage(fullRaw, accountId);
  const isVideo = m != null && isVideoMedia(m);

  if (!m || (!locked && !full && !isVideo && !isAudio)) return null;

  return (
    <MediaLightboxDialog
      m={m}
      accountId={accountId}
      index={index}
      count={count}
      locked={locked}
      isAudio={isAudio}
      isVideo={isVideo}
      full={full}
      onClose={onClose}
      onIndex={onIndex}
    />
  );
}

function MediaLightboxDialog({
  m,
  accountId,
  index,
  count,
  locked,
  isAudio,
  isVideo,
  full,
  onClose,
  onIndex,
}: {
  m: OFMedia;
  accountId: string | null;
  index: number;
  count: number;
  locked: boolean;
  isAudio: boolean;
  isVideo: boolean;
  full: string;
  onClose: () => void;
  onIndex: (next: number) => void;
}) {
  const palette = useInflowwPalette();
  const [loadedIndex, setLoadedIndex] = useState<number | null>(null);
  const loaded = loadedIndex === index;
  const boxRef = useRef<HTMLDivElement>(null);
  useModalFocus(boxRef, onClose);
  useBodyScrollLock();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.target instanceof HTMLMediaElement) return;
      if (count > 1 && e.key === "ArrowLeft") {
        e.preventDefault();
        onIndex((index - 1 + count) % count);
      } else if (count > 1 && e.key === "ArrowRight") {
        e.preventDefault();
        onIndex((index + 1) % count);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [index, count, onIndex]);

  return createPortal(
    <div
      ref={boxRef}
      tabIndex={-1}
      className={cn(MP.ours.MessageList.zoomBackdrop, "fixed bg-black/90 flex items-center justify-center outline-none")}
      style={palette}
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Media preview"
    >
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onClose();
        }}
        aria-label="Close image"
        title="Close image"
        className="absolute top-4 right-4 z-10 w-10 h-10 grid place-items-center rounded-full bg-white/10 hover:bg-white/20 text-white text-2xl leading-none"
      >
        ×
      </button>

      {count > 1 && (
        <>
          <button
            type="button"
            aria-label="Previous image"
            title="Previous image"
            onClick={(e) => {
              e.stopPropagation();
              onIndex((index - 1 + count) % count);
            }}
            className="absolute left-3 top-1/2 -translate-y-1/2 z-10 w-11 h-11 grid place-items-center rounded-full bg-white/10 hover:bg-white/20 text-white text-3xl leading-none"
          >
            ‹
          </button>
          <button
            type="button"
            aria-label="Next image"
            title="Next image"
            onClick={(e) => {
              e.stopPropagation();
              onIndex((index + 1) % count);
            }}
            className="absolute right-3 top-1/2 -translate-y-1/2 z-10 w-11 h-11 grid place-items-center rounded-full bg-white/10 hover:bg-white/20 text-white text-3xl leading-none"
          >
            ›
          </button>
          <div className="absolute bottom-4 left-1/2 -translate-x-1/2 z-10 text-white/80 text-xs bg-black/40 rounded-full px-3 py-1">
            {index + 1} / {count}
          </div>
        </>
      )}

      <div className={cn(MP.ours.MessageList.zoomFrame, "relative")} onClick={(e) => e.stopPropagation()}>
        {locked ? <span className="text-white" role="status">Locked media</span> : isVideo ? (
          <ViewerVideo key={index} media={m} accountId={accountId} />
        ) : isAudio ? (
          <VoicePlayer key={index} url={voiceUrl(m)} accountId={accountId} autoPlay />
        ) : (
          <>
            {!loaded && (
              <div className="absolute inset-0 grid place-items-center text-white/70 text-sm">
                loading…
              </div>
            )}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={full}
              alt=""
              onLoad={() => setLoadedIndex(index)}
              className={cn(
                MP.ours.MessageList.zoomImage, "object-contain transition-opacity duration-150",
                loaded ? "opacity-100" : "opacity-0",
              )}
            />
          </>
        )}
      </div>
    </div>,
    document.body,
  );
}
