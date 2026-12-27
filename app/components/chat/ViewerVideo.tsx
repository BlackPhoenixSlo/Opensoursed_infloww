"use client";

import { useQualityVideo, VideoQualityButton } from "@/hooks/useVideoQuality";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { MP } from "@/lib/messagesPro";
import { stillUrl } from "@/lib/ofMedia";
import type { OFMedia } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { LIGHTBOX_VIDEO, playbackRenditions } from "@/lib/videoQuality";

type ViewerVideoProps = { media: OFMedia; accountId: string | null };

export function ViewerVideo(props: ViewerVideoProps) {
  return <ViewerVideoPlayer key={`${props.accountId}:${props.media.id}`} {...props} />;
}

function ViewerVideoPlayer({ media, accountId }: ViewerVideoProps) {
  const { videoProps, failed, label, alternateLabel, canSwitch, toggle, box } = useQualityVideo(playbackRenditions(media, (src) => proxyImage(src, accountId)));
  const poster = proxyImage(stillUrl(media), accountId, null, thumbWidth(480), "contain");
  if (!videoProps.src) {
    return (
      <div className="flex flex-col items-center">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {poster && <img src={poster} alt="" className={cn(MP.ours.MessageList.zoomImage, "object-contain")} />}
        <div className={cn(MP.ours.MessageList.zoomNotice, "bg-black/60 text-white")}>{failed ? "Couldn't load this video." : "Video not available"}</div>
      </div>
    );
  }
  return (
    <div className="relative">
      <video
        {...videoProps}
        controls
        playsInline
        preload="metadata"
        poster={poster || undefined}
        className={LIGHTBOX_VIDEO}
        style={box}
      />
      {canSwitch && <VideoQualityButton label={label} alternateLabel={alternateLabel} onToggle={toggle} />}
    </div>
  );
}
