export type VideoQuality = "low" | "hd";

export interface VideoSourced {
  url?: string | null;
  videoSources?: Record<string, string | null | undefined> | null;
  files?: {
    full?: { url?: string | null } | null;
    source?: { url?: string | null } | null;
  } | null;
}

export function videoSrc(m: VideoSourced, q: VideoQuality): string | null {
  const low = m.videoSources?.["240"] || null;
  const mid = m.videoSources?.["720"] || null;
  const full = m.files?.full?.url || m.files?.source?.url || m.url || null;
  return q === "low" ? low || mid || full : full || mid || low;
}

export function isVideoQuality(v: unknown): v is VideoQuality {
  return v === "low" || v === "hd";
}

export const LIGHTBOX_VIDEO = "h-[88dvh] w-auto max-w-[95vw] object-contain rounded-md bg-black";

export function lightboxBox(aspect: number | null): { width: string; height: "auto"; aspectRatio: number } | undefined {
  if (!aspect || !Number.isFinite(aspect) || aspect <= 0) return undefined;
  return { width: `min(95vw, calc(88dvh * ${aspect}))`, height: "auto", aspectRatio: aspect };
}
