import { registerIdentityReset } from "./identityReset";

export const IMG_BLOBS_MAX = 100;
export const IMG_BLOBS_MAX_BYTES = 24 * 1024 * 1024;
const blobs = new Map<string, Promise<Blob | null>>();
const bytesByKey = new Map<string, number>();
let totalBytes = 0;

function dropKey(key: string): void {
  blobs.delete(key);
  const sz = bytesByKey.get(key);
  if (sz !== undefined) {
    bytesByKey.delete(key);
    totalBytes = Math.max(0, totalBytes - sz);
  }
}

function evictOverflow(): void {
  while (blobs.size > IMG_BLOBS_MAX || (totalBytes > IMG_BLOBS_MAX_BYTES && blobs.size > 1)) {
    const old = blobs.keys().next().value;
    if (old === undefined) break;
    dropKey(old);
  }
}

export function imgBlobCount(): number {
  return blobs.size;
}

export function isCacheableImgResp(resp: { headers?: { get(name: string): string | null } }): boolean {
  return !/\bno-store\b/i.test(resp.headers?.get("cache-control") || "");
}

export function imgIdentity(proxied: string): string | null {
  const q = proxied.indexOf("?");
  if (q < 0 || proxied.slice(0, q) !== "/img") return null;
  const params = new URLSearchParams(proxied.slice(q + 1));
  const u = params.get("u");
  if (!u) return null;
  try {
    const url = new URL(u);
    const w = params.get("w") ?? "";
    const fit = params.get("fit") ?? "";
    const variant = w || fit ? `|w=${w}|fit=${fit}` : "";
    const pathKey = url.host.toLowerCase() === "service.privacy.com.br"
      ? `${url.host}${url.pathname}${url.search}`
      : `${url.host}${url.pathname}`;
    return `${params.get("account_id") ?? ""}|${pathKey}${variant}`;
  } catch {
    return null;
  }
}

export function cachedImg(key: string): Promise<Blob | null> | undefined {
  const p = blobs.get(key);
  if (p) { blobs.delete(key); blobs.set(key, p); }
  return p;
}

export type ImgLoadResult = { blob: Blob; cacheable: boolean };

export function rememberImgResult(key: string, load: Promise<ImgLoadResult | null>): Promise<Blob | null> {
  const settled = load.catch(() => null);
  const p = settled.then((r) => r?.blob ?? null);
  dropKey(key);
  blobs.set(key, p);
  void settled.then((r) => {
    if (blobs.get(key) !== p) return;
    if (!r || !r.cacheable) {
      dropKey(key);
      return;
    }
    const sz = typeof r.blob.size === "number" ? r.blob.size : 0;
    if (sz > IMG_BLOBS_MAX_BYTES) {
      dropKey(key);
      return;
    }
    bytesByKey.set(key, sz);
    totalBytes += sz;
    evictOverflow();
  });
  evictOverflow();
  return p;
}

export function rememberImg(key: string, load: Promise<Blob | null>): Promise<Blob | null> {
  return rememberImgResult(key, load.then((blob) => (blob ? { blob, cacheable: true } : null)));
}

export function preloadImg(proxied: string): void {
  const key = imgIdentity(proxied);
  if (!key || blobs.has(key) || typeof fetch === "undefined") return;
  rememberImgResult(
    key,
    fetch(proxied, { priority: "low", headers: { Accept: "image/webp,*/*" } } as RequestInit)
      .then(async (r) => (r.ok ? { blob: await r.blob(), cacheable: isCacheableImgResp(r) } : null)),
  );
}

export function resetImgBlobs(): void {
  blobs.clear();
  bytesByKey.clear();
  totalBytes = 0;
}

registerIdentityReset(resetImgBlobs);
