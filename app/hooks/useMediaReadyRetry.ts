import { useEffect, useState } from "react";

import type { OFMedia, OFMessage } from "@/lib/relay";
import { toUtcIso } from "@/lib/threadCache";

export const RETRY_DELAYS_MS = [3_000, 6_000, 12_000, 24_000, 30_000, 45_000];
const RECENT_MS = 10 * 60_000;

export function mediaProcessing(m: OFMedia): boolean {
  if (m.hasError || m.canView === false) return false;
  if (m.isReady === false) return true;
  return !(m.url || Object.values(m.files ?? {}).some((f) => f?.url));
}

// OF converts a fresh upload after the send returns, and no event says when it is done.
export function processingKey(list: OFMessage[] | undefined, now: number): string {
  const ids: string[] = [];
  for (const m of list ?? []) {
    if (m._pending || m._failed || !m.media?.length) continue;
    if (m._tempId != null && String(m.id) === String(m._tempId)) continue;
    const at = Date.parse(toUtcIso(m.createdAt));
    if (!Number.isFinite(at) || now - at > RECENT_MS) continue;
    if (m.media.some(mediaProcessing)) ids.push(String(m.id));
  }
  return ids.join(",");
}

export function retryDelay(attempt: number): number | null {
  return RETRY_DELAYS_MS[attempt] ?? null;
}

export function useMediaReadyRetry(
  chat: string, list: OFMessage[] | undefined, fetchedAt: number, refetch: () => unknown,
): void {
  const key = processingKey(list, fetchedAt);
  const round = `${chat}|${key}`;
  const [tries, setTries] = useState({ round, attempt: 0 });
  const attempt = tries.round === round ? tries.attempt : 0;
  useEffect(() => {
    if (!key) return;
    const delay = retryDelay(attempt);
    if (delay == null) return;
    const t = setTimeout(() => {
      void refetch();
      setTries({ round, attempt: attempt + 1 });
    }, delay);
    return () => clearTimeout(t);
  }, [key, round, attempt, refetch]);
}
