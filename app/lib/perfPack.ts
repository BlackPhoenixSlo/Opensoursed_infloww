import type { PerfEvent } from "./perfLog";

const utf8 = typeof TextEncoder === "function" ? new TextEncoder() : null;
export const byteLen = (s: string) => (utf8 ? utf8.encode(s).length : s.length * 3);
export const eventId = (e: PerfEvent) => `${e.meta?.docId}:${e.meta?.seq}`;

export function packChunks<T>(items: readonly T[], size: (item: T) => number, maxItems: number, maxBytes: number): T[][] {
  const out: T[][] = [];
  let cur: T[] = [];
  let bytes = 0;
  for (const item of items) {
    const n = size(item);
    if (cur.length > 0 && (cur.length >= maxItems || bytes + n + 1 > maxBytes)) {
      out.push(cur);
      cur = [];
      bytes = 0;
    }
    bytes += n + (cur.length > 0 ? 1 : 0);
    cur.push(item);
  }
  if (cur.length > 0) out.push(cur);
  return out;
}
