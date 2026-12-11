import type { VaultMedia } from "@/lib/relay";
import { videoSrc } from "@/lib/videoQuality";

// Never falls back to files.preview.url: it is a poster JPEG, which <video> and /img/scrub cannot play.
export function progressiveVideoSrc(m: VaultMedia): string | null {
  return m.type === "video" ? videoSrc(m, "low", true) : null;
}

export function gifClipSrc(m: VaultMedia): string | null {
  return m.type === "gif" ? videoSrc(m, "low") : null;
}

// DRM-only videos are SAMPLE-AES encrypted: these OF poster frames are their only renderable form.
export function videoPosterFrames(m: VaultMedia): string[] {
  return (m.files?.preview?.options ?? [])
    .map((o) => o?.url)
    .filter((u): u is string => !!u);
}

// DRM is per file (set at upload under the content-protection setting), not a live account property: key off files.drm.
export function isDrmVideo(m: VaultMedia): boolean {
  if (m.type !== "video") return false;
  const man = m.files?.drm?.manifest;
  return !!(man?.hls || man?.dash);
}

// Defensive: if OF ships both a manifest and a progressive mp4, prefer playing the mp4.
export function isDrmOnlyVideo(m: VaultMedia): boolean {
  return isDrmVideo(m) && !progressiveVideoSrc(m);
}
