"use client";

import type { OFMedia } from "@/lib/relay";
import { fmtDuration } from "@/lib/format";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { fullQualityVideoSrc } from "@/lib/videoQuality";

export function isVideoMedia(m: OFMedia): boolean {
  return m.type === "video";
}

export function clipUrl(m: OFMedia): string | null {
  if (m.canView === false) return null;
  return fullQualityVideoSrc(m);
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
