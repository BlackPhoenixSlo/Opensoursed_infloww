"use client";


import { FanOnlineDot } from "@/components/chat/OnlineDot";
import type { FanId } from "@/lib/fanId";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { cn } from "@/lib/utils";

export default function FanAvatar({
  url,
  accountId,
  alt,
  fanId,
}: {
  url: string | null;
  accountId: string;
  alt: string;
  fanId?: FanId | null;
}) {
  const src = url ? proxyImage(url, accountId, null, thumbWidth(40), "cover") : "";
  return (
    <div className="relative flex-shrink-0">
      <div
        className={cn(
          "w-10 h-10 rounded-full bg-bg-elev-1 border border-border overflow-hidden",
        )}
      >
        {src ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={src}
            alt={alt}
            loading="lazy"
            decoding="async"
            width={40}
            height={40}
            className="w-full h-full object-cover"
          />
        ) : (
          <div className="w-full h-full grid place-items-center text-fg-dim text-xs">
            {alt[0]?.toUpperCase() ?? "?"}
          </div>
        )}
      </div>
      {fanId != null && <FanOnlineDot accountId={accountId} fanId={fanId} />}
    </div>
  );
}
