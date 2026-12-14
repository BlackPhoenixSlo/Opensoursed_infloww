import { readCompactMedia } from "@/hooks/useCompactMedia";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import type { OFMedia, OFMediaFiles, OFMessage } from "@/lib/relay";

// OF stores a gif as an mp4, so a gif's `full` is a video whatever its `type` says.
const NON_IMAGE_EXTS = [
  ".mp4", ".m3u8", ".mov", ".webm", ".m4v",
  ".mp3", ".m4a", ".wav", ".aac", ".ogg", ".opus",
];

// `thumb` is a 300x300 centre-crop of a portrait: wrong default; `preview` keeps the aspect ratio. Mirrors of_shapes._VISION_VARIANTS.
const VISION_VARIANTS: (keyof OFMediaFiles)[] = [
  "preview", "full", "source", "squarePreview", "thumb",
];

function isNonImageUrl(url: string | null | undefined): boolean {
  if (!url) return false;
  const path = url.split("?")[0].toLowerCase();
  return NON_IMAGE_EXTS.some((ext) => path.endsWith(ext));
}

export function stillUrl(media: OFMedia | null | undefined): string | null {
  if (!media) return null;
  const files = media.files;
  if (files) {
    for (const key of VISION_VARIANTS) {
      const url = files[key]?.url;
      if (url && !isNonImageUrl(url)) return url;
    }
  }
  const loose = media.url;
  return loose && !isNonImageUrl(loose) ? loose : null;
}

export function thumbUrl(m: OFMedia): string | null {
  return m.type === "video" ? stillUrl(m) : m.files?.thumb?.url || m.files?.source?.url || m.url || null;
}

export function preloadImages(urls: string[]): void {
  if (typeof Image === "undefined") return;
  for (const u of urls) {
    if (!u) continue;
    const img = new Image();
    img.src = u;
  }
}

export const CHAT_THUMB_COMPACT_PX = 64;
export const CHAT_THUMB_NORMAL_PX = 155;
export const CHAT_THUMB_FIT = "contain" as const;

export function chatThumbWidth(compact = readCompactMedia()): number {
  return thumbWidth(compact ? CHAT_THUMB_COMPACT_PX : CHAT_THUMB_NORMAL_PX);
}

export function chatThumbUrl(rawUrl: string | null | undefined, accountId: string | null | undefined, compact?: boolean): string {
  return proxyImage(rawUrl, accountId, null, chatThumbWidth(compact), CHAT_THUMB_FIT);
}

export function newestThumbs(msgs: readonly { media?: OFMessage["media"] }[], accountId: string, n: number): string[] {
  const urls: string[] = [];
  const w = chatThumbWidth();
  for (let i = msgs.length - 1; i >= 0 && urls.length < n; i--) {
    for (const m of msgs[i].media ?? []) {
      if (m.type === "audio") continue;
      const u = proxyImage(thumbUrl(m), accountId, null, w, CHAT_THUMB_FIT);
      if (u) urls.push(u);
      if (urls.length >= n) break;
    }
  }
  return urls;
}

export function giphyUrl(giphyId: string): string {
  // Fansly's shim puts a full url in `giphyId` (KLIPY, not Giphy); only a bare giphy id gets wrapped.
  if (/^https?:\/\//i.test(giphyId)) return giphyId;
  return `https://media.giphy.com/media/${giphyId}/giphy.gif`;
}
