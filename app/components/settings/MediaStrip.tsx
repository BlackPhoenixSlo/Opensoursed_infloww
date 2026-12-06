"use client";

import type { SavedReply } from "@/lib/relay";
import { proxyImage } from "@/lib/mediaUrl";

type StripMedia = { id: number; type?: string; files?: SavedReply["media"][number]["files"] };

export function MediaStrip({
  media, accountId, thumbSrc,
}: {
  media: StripMedia[];
  accountId: string | null;
  thumbSrc?: (m: StripMedia) => string | null;
}) {
  return (
    <div className="flex items-center gap-1.5 mt-2 flex-wrap">
      {media.slice(0, 6).map((m) => {
        const signed = proxyImage(
          m.files?.thumb?.url || m.files?.squarePreview?.url || m.files?.preview?.url || null, accountId, m.id);
        const thumb = thumbSrc ? thumbSrc(m) : signed;
        return (
          <div key={m.id} data-media-id={m.id} data-media-type={m.type ?? undefined}
               className="relative w-10 h-10 rounded border border-border overflow-hidden bg-bg-elev-1">
            {thumb ? (
              <img src={thumb} alt="" loading="lazy" decoding="async" className="w-full h-full object-cover"
                 onError={(e) => {
                   const img = e.currentTarget;
                   if (signed && !img.dataset.fallback) { img.dataset.fallback = "1"; img.src = signed; }
                 }} />
            ) : (
              <div className="w-full h-full grid place-items-center text-[9px] text-fg-dim">
                {m.type ?? "?"}
              </div>
            )}
            {thumb && m.type === "video" && (
              <span aria-label="Video" title="Video"
                    className="absolute inset-0 grid place-items-center bg-black/30 text-white text-[13px] leading-none">▶</span>
            )}
          </div>
        );
      })}
      {media.length > 6 && (
        <span className="text-[10px] text-fg-dim">+{media.length - 6}</span>
      )}
    </div>
  );
}
