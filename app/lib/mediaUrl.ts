import { type VaultMedia } from "@/lib/relayTypes";
import { resolveShareToken } from "@/lib/shareToken";

export const MEDIA_PLACEHOLDER = `data:image/svg+xml,${encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><rect width="40" height="40" fill="#4b5058"/>'
  + '<circle cx="27" cy="13" r="4" fill="#9aa0a8"/><path d="M5 33l11-13 7 8 4-4 8 9z" fill="#9aa0a8"/></svg>',
)}`;

export type ImageFit = "contain" | "cover";

const THUMB_BUCKETS = [48, 64, 96, 120, 160, 240, 320, 360, 480, 600, 720, 960] as const;

export function thumbWidth(cssPx: number, dpr?: number): number {
  const rawScale = dpr ?? (typeof window !== "undefined" && window.devicePixelRatio > 0 ? window.devicePixelRatio : 2);
  const scale = Math.min(2, Math.max(1, rawScale));
  const need = Math.ceil(Math.max(1, cssPx) * scale);
  for (const b of THUMB_BUCKETS) {
    if (b >= need) return b;
  }
  return THUMB_BUCKETS[THUMB_BUCKETS.length - 1];
}

export function withThumbParams(url: string, width: number, fit?: ImageFit | null): string {
  if (!url || width <= 0) return url;
  if (!url.startsWith("/admin/vault-ai/") && !url.startsWith("/img?")) return url;
  const qIdx = url.indexOf("?");
  const base = qIdx < 0 ? url : url.slice(0, qIdx);
  const params = new URLSearchParams(qIdx < 0 ? "" : url.slice(qIdx + 1));
  params.set("w", String(width));
  if (fit) params.set("fit", fit);
  return `${base}?${params.toString()}`;
}

// OF signs CDN urls for the account's egress IP (AWS:SourceIp /32), so the browser 403s; /img fetches via the account's client.
export function proxyImage(
  url: string | null | undefined,
  accountId: string | null | undefined,
  mediaId?: number | null,
  width?: number | null,
  fit?: ImageFit | null,
): string {
  if (!url) return "";
  if (url.startsWith("blob:") || url.startsWith("data:")) return url;
  if (!accountId) return url;
  const tok = resolveShareToken();
  const params = new URLSearchParams();
  params.set("u", url);
  params.set("account_id", accountId);
  if (mediaId != null) params.set("media_id", String(mediaId));
  if (width != null && width > 0) {
    params.set("w", String(width));
    if (fit) params.set("fit", fit);
  }
  if (tok) params.set("t", tok);
  return `/img?${params.toString()}`;
}

export function proxyScrubFrame(
  url: string | null | undefined,
  accountId: string | null | undefined,
  frameIdx: number,
  duration?: number | null,
  sessionId?: string | null,
  mediaId?: number | null,
): string {
  if (!url || !accountId) return "";
  if (url.startsWith("blob:") || url.startsWith("data:")) return "";
  const tok = resolveShareToken();
  const params = new URLSearchParams();
  params.set("u", url);
  params.set("account_id", accountId);
  params.set("i", String(frameIdx));
  if (typeof duration === "number" && duration > 0) {
    params.set("dur", String(duration));
  }
  if (sessionId) params.set("sid", sessionId);
  if (mediaId != null) params.set("media_id", String(mediaId));
  if (tok) params.set("t", tok);
  return `/img/scrub?${params.toString()}`;
}


export function proxyMediaThumb(
  media: Pick<VaultMedia, "files">,
  accountId: string | null | undefined,
  mediaId?: number,
  cssPx = 120,
  fit: ImageFit = "cover",
): string {
  const files = media.files;
  return proxyImage(
    files?.thumb?.url || files?.squarePreview?.url || files?.preview?.url,
    accountId,
    mediaId != null && mediaId > 0 ? mediaId : null,
    thumbWidth(cssPx),
    fit,
  );
}

export const VAULT_TILE_CSS_PX = 180;
export const FAN_ROW_AVATAR_CSS_PX = 40;
export const CHAT_HEADER_AVATAR_CSS_PX = 36;

export function vaultTileThumb(m: VaultMedia, accountId: string | null | undefined, cssPx = VAULT_TILE_CSS_PX): string {
  // Avoid a fresh OF lookup per vault grid tile.
  if (m._thumb) return withThumbParams(m._thumb, thumbWidth(cssPx), "cover");
  return proxyMediaThumb(m, accountId, undefined, cssPx, "cover");
}

export function mirrorThumbSrc(
  accountId: string,
  mediaId: number | string,
  stored = false,
  width?: number | null,
  fit?: ImageFit | null,
): string {
  const base = `/admin/vault-ai/thumb?account_id=${encodeURIComponent(accountId)}&media_id=${encodeURIComponent(String(mediaId))}${stored ? "&stored=1" : ""}`;
  return width != null && width > 0 ? withThumbParams(base, width, fit) : base;
}

export function mirrorFullSrc(
  accountId: string,
  mediaId: number | string,
  width?: number | null,
  fit?: ImageFit | null,
): string {
  const base = `/admin/vault-ai/image?account_id=${encodeURIComponent(accountId)}&media_id=${encodeURIComponent(String(mediaId))}`;
  return width != null && width > 0 ? withThumbParams(base, width, fit) : base;
}

export function mirrorPosterSrc(
  accountId: string,
  mediaId: number | string,
  i: number,
  width?: number | null,
  fit?: ImageFit | null,
): string {
  const base = `/admin/vault-ai/poster?account_id=${encodeURIComponent(accountId)}&media_id=${encodeURIComponent(String(mediaId))}&i=${i}`;
  return width != null && width > 0 ? withThumbParams(base, width, fit) : base;
}
