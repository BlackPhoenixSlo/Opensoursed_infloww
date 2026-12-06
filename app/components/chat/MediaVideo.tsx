"use client";


import { useEffect } from "react";

import { useQualityVideo, VideoQualityButton } from "@/hooks/useVideoQuality";
import type { OFMedia } from "@/lib/relay";
import { fmtDuration } from "@/lib/format";
import { proxyImage } from "@/lib/mediaUrl";
import { stillUrl } from "@/lib/ofMedia";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { LIGHTBOX_VIDEO, videoSrc, type VideoQuality } from "@/lib/videoQuality";

export function isVideoMedia(m: OFMedia): boolean {
  return m.type === "video";
}

export function clipUrl(m: OFMedia): string | null {
  if (m.canView === false) return null;
  return m.files?.full?.url || m.files?.source?.url || m.url || null;
}

function playableSrc(m: OFMedia, q: VideoQuality, accountId: string | null): string | null {
  return m.canView === false ? null : proxyImage(videoSrc(m, q), accountId) || null;
}

export function mediaCountLabel(items: OFMedia[]): string {
  if (items.length < 2) return "";
  const n = { photo: 0, video: 0, audio: 0 };
  for (const m of items) n[m.type === "video" ? "video" : m.type === "audio" ? "audio" : "photo"]++;
  return [
    n.photo ? `${n.photo} photo${n.photo > 1 ? "s" : ""}` : "",
    n.video ? `${n.video} video${n.video > 1 ? "s" : ""}` : "",
    n.audio ? `${n.audio} audio` : "",
  ].filter(Boolean).join(" · ");
}

export function VideoTileMarks({ media, glyph, duration }: { media: OFMedia; glyph: boolean; duration: boolean }) {
  const label = duration ? fmtDuration(media.duration ?? media.files?.full?.duration) : "";
  return (
    <>
      {glyph && (
        <span
          role="img"
          aria-label="Video"
          className={cn(MP.ours.MessageList.tilePlay, "absolute grid place-items-center bg-black/55 text-white z-10 pointer-events-none")}
        >
          ▶
        </span>
      )}
      {label && (
        <span className={cn(MP.ours.MessageList.tileDuration, "absolute bg-black/60 text-white z-10 pointer-events-none")}>
          {label}
        </span>
      )}
    </>
  );
}

export function ViewerVideo({ media, accountId }: { media: OFMedia; accountId: string | null }) {
  const { ref, src, quality, canSwitch, toggle, onLoadedMetadata, box } = useQualityVideo(
    playableSrc(media, "low", accountId),
    playableSrc(media, "hd", accountId),
  );
  useEffect(() => {
    const el = ref.current;
    return () => el?.pause();
  }, [ref]);
  const poster = proxyImage(stillUrl(media), accountId);
  if (!src) {
    return (
      <div className="flex flex-col items-center">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {poster && <img src={poster} alt="" className={cn(MP.ours.MessageList.zoomImage, "object-contain")} />}
        <div className={cn(MP.ours.MessageList.zoomNotice, "bg-black/60 text-white")}>Video not available</div>
      </div>
    );
  }
  return (
    <div className="relative">
      <video
        ref={ref}
        controls
        playsInline
        preload="metadata"
        poster={poster || undefined}
        src={src}
        onLoadedMetadata={onLoadedMetadata}
        className={LIGHTBOX_VIDEO}
        style={box}
      />
      {canSwitch && <VideoQualityButton quality={quality} onToggle={toggle} />}
    </div>
  );
}
