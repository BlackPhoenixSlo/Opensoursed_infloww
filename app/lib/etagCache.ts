export const MAX_ETAG_ENTRIES = 128;
export const MAX_ETAG_ENTRY_BYTES = 512 * 1024;
export const MAX_ETAG_TOTAL_BYTES = 4 * 1024 * 1024;

export interface EtagEntry {
  etag: string;
  text: string;
}

interface StoredEntry extends EtagEntry {
  bytes: number;
}

const entries = new Map<string, StoredEntry>();
let totalBytes = 0;

function entryBytes(etag: string, text: string): number {
  return (etag.length + text.length) * 2;
}

export function scopedEtagKey(headers: Headers, url: string): string {
  return `${headers.get("X-Account-Id") ?? ""}\0${headers.get("X-Employee-Id") ?? ""}\0${url}`;
}

export function scopedEtagGet(key: string): EtagEntry | undefined {
  const hit = entries.get(key);
  if (!hit) return undefined;
  entries.delete(key);
  entries.set(key, hit);
  return hit;
}

export function scopedEtagSet(key: string, etag: string, text: string): void {
  const prev = entries.get(key);
  if (prev) {
    totalBytes -= prev.bytes;
    entries.delete(key);
  }
  const bytes = entryBytes(etag, text);
  if (!etag || !text || bytes > MAX_ETAG_ENTRY_BYTES) return;
  entries.set(key, { etag, text, bytes });
  totalBytes += bytes;
  while (entries.size > MAX_ETAG_ENTRIES || totalBytes > MAX_ETAG_TOTAL_BYTES) {
    const oldest = entries.keys().next().value;
    if (oldest === undefined) break;
    const victim = entries.get(oldest);
    if (victim) totalBytes -= victim.bytes;
    entries.delete(oldest);
  }
}

export function scopedEtagBytes(): number {
  return totalBytes;
}

export function clearScopedEtagCache(): void {
  entries.clear();
  totalBytes = 0;
}
