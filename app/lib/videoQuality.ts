export type VideoQuality = "low" | "hd";

export interface VideoSourced {
  url?: string | null;
  videoSources?: Record<string, string | null | undefined> | null;
  files?: {
    full?: { url?: string | null } | null;
    source?: { url?: string | null } | null;
  } | null;
}

export function fullQualityVideoSrc(m: VideoSourced, vault = false): string | null {
  return m.files?.full?.url || (!vault && (m.files?.source?.url || m.url)) || null;
}

function videoRenditions(m: VideoSourced, vault = false) {
  return [
    { src: m.videoSources?.["240"], label: "240p" },
    { src: m.videoSources?.["720"], label: "720p" },
    { src: fullQualityVideoSrc(m, vault), label: "HD" },
  ].flatMap(({ src, label }) => src ? [{ src, label }] : []);
}

export type VideoRendition = ReturnType<typeof videoRenditions>[number];

export function playbackRenditions(
  media: VideoSourced & { canView?: boolean | null },
  proxy: (src: string, mediaId?: number) => string,
  vaultMediaId?: number,
): VideoRendition[] {
  const vault = vaultMediaId !== undefined;
  if (!vault && media.canView === false) return [];

  const sources = new Set<string>();
  return videoRenditions(media, vault).flatMap(({ src, label }) => {
    const proxied = proxy(src, vaultMediaId);
    if (!proxied || sources.has(proxied)) return [];
    sources.add(proxied);
    return [{ src: proxied, label }];
  });
}

export function videoSrc(m: VideoSourced, q: VideoQuality, vault = false): string | null {
  const renditions = videoRenditions(m, vault);
  return (q === "low" ? renditions[0] : renditions.at(-1))?.src ?? null;
}

export function isVideoQuality(v: unknown): v is VideoQuality {
  return v === "low" || v === "hd";
}

export const LIGHTBOX_VIDEO = "h-[88dvh] w-auto max-w-[92vw] object-contain rounded-md bg-black";

export function lightboxBox(aspect: number | null): { width: string; height: "auto"; aspectRatio: number } | undefined {
  if (!aspect || !Number.isFinite(aspect) || aspect <= 0) return undefined;
  return { width: `min(92vw, calc(88dvh * ${aspect}))`, height: "auto", aspectRatio: aspect };
}
