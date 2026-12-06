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
