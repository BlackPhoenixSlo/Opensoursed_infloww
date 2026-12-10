"use client";

import { useState } from "react";
import { blurImageClass, useBlurMode } from "@/hooks/useBlurMode";
import type { SavedReply } from "@/lib/relay";
import { mirrorThumbSrc, proxyMediaThumb } from "@/lib/mediaUrl";

type StripMedia = SavedReply["media"][number];

function MediaTile({
  media, primary, fallback, blurClass, placeholder,
}: {
  media: StripMedia;
  primary: string;
  fallback: string;
  blurClass: string;
  placeholder?: string;
}) {
  const [stage, setStage] = useState<"primary" | "fallback" | "failed">("primary");
  const real = stage === "primary" ? primary : stage === "fallback" ? fallback : "";
  const src = real || placeholder;
  return (
    <div data-media-id={media.id} data-media-type={media.type}
         className="relative w-10 h-10 rounded border border-border overflow-hidden bg-bg-elev-1">
      {src ? (
        <img key={src} src={src} alt="" loading="lazy" decoding="async" data-placeholder={real ? undefined : ""}
             className={`w-full h-full object-cover ${real ? blurClass : ""}`}
             onError={() => real && setStage(stage === "primary" && fallback && fallback !== primary ? "fallback" : "failed")} />
      ) : (
        <div className="w-full h-full grid place-items-center text-[9px] text-fg-dim">
          {media.type ?? "?"}
        </div>
      )}
      {src && media.type === "video" && (
        <span aria-label="Video" title="Video"
              className="pointer-events-none absolute inset-0 grid place-items-center bg-black/30 text-white text-[13px] leading-none">▶</span>
      )}
    </div>
  );
}

export function MediaStrip({
  media, accountId, mirror, placeholder,
}: {
  media: StripMedia[];
  accountId: string | null;
  mirror?: "stored" | "live";
  placeholder?: string;
}) {
  const [blur] = useBlurMode();
  const blurClass = blurImageClass(blur);
  const tiles = !media.length && placeholder ? [{ id: 0 }] : media;
  return (
    <div className="flex items-center gap-1.5 mt-2 flex-wrap">
      {tiles.slice(0, 6).map((m) => {
        if (m.type === "audio" || !media.length) {
          return <MediaTile key={m.id} media={m} primary="" fallback="" blurClass={blurClass} placeholder={placeholder} />;
        }
        const fallback = proxyMediaThumb(m, accountId, m.id);
        const primary = mirror && accountId ? mirrorThumbSrc(accountId, m.id, mirror === "stored") : fallback;
        return (
          <MediaTile key={JSON.stringify([m.id, primary, fallback])} media={m}
                     primary={primary} fallback={fallback} blurClass={blurClass} placeholder={placeholder} />
        );
      })}
      {media.length > 6 && (
        <span className="text-[10px] text-fg-dim">+{media.length - 6}</span>
      )}
    </div>
  );
}
