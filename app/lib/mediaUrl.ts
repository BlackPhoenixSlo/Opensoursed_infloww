import { type VaultMedia } from "@/lib/relayTypes";
import { resolveShareToken } from "@/lib/shareToken";

export const MEDIA_PLACEHOLDER = `data:image/svg+xml,${encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><rect width="40" height="40" fill="#4b5058"/>'
  + '<circle cx="27" cy="13" r="4" fill="#9aa0a8"/><path d="M5 33l11-13 7 8 4-4 8 9z" fill="#9aa0a8"/></svg>',
)}`;

// OF signs CDN urls for the account's egress IP (AWS:SourceIp /32), so the browser 403s; /img fetches via the account's client.
export function proxyImage(
  url: string | null | undefined,
  accountId: string | null | undefined,
  mediaId?: number | null,
  width?: number | null,
): string {
  if (!url) return "";
  if (url.startsWith("blob:") || url.startsWith("data:")) return url;
  if (!accountId) return url;
  const tok = resolveShareToken();
  const params = new URLSearchParams();
  params.set("u", url);
  params.set("account_id", accountId);
  if (mediaId != null) params.set("media_id", String(mediaId));
  if (width != null && width > 0) params.set("w", String(width));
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
): string {
  const files = media.files;
  return proxyImage(files?.thumb?.url || files?.squarePreview?.url || files?.preview?.url,
    accountId, mediaId != null && mediaId > 0 ? mediaId : null, 480);
}

export function vaultTileThumb(m: VaultMedia, accountId: string | null | undefined): string {
  // Avoid a fresh OF lookup per vault grid tile.
  return m._thumb || proxyMediaThumb(m, accountId);
}

export function mirrorThumbSrc(accountId: string, mediaId: number | string, stored = false): string {
  return `/admin/vault-ai/thumb?account_id=${encodeURIComponent(accountId)}&media_id=${encodeURIComponent(String(mediaId))}${stored ? "&stored=1" : ""}`;
}

export function mirrorFullSrc(accountId: string, mediaId: number | string): string {
  return `/admin/vault-ai/image?account_id=${encodeURIComponent(accountId)}&media_id=${encodeURIComponent(String(mediaId))}`;
}

export function mirrorPosterSrc(accountId: string, mediaId: number | string, i: number): string {
  return `/admin/vault-ai/poster?account_id=${encodeURIComponent(accountId)}&media_id=${encodeURIComponent(String(mediaId))}&i=${i}`;
}
