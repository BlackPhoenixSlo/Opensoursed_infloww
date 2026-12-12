import { useEffect } from "react";

import type { OFMedia, OFMessage } from "@/lib/relay";
import { toUtcIso } from "@/lib/threadCache";

export const RETRY_AT_MS = [3_000, 9_000, 21_000, 45_000, 75_000, 120_000];
const RECENT_MS = 10 * 60_000;

export function mediaProcessing(m: OFMedia): boolean {
  if (m.hasError || m.canView === false) return false;
  if (m.isReady === false) return true;
  return !(m.url || Object.values(m.files ?? {}).some((f) => f?.url));
}

function sentAt(m: OFMessage): number {
  return Date.parse(toUtcIso(m.createdAt));
}

// OF converts a fresh upload after the send returns, and no event says when it is done.
export function inMediaWait(m: OFMessage, now: number): boolean {
  if (m._pending || m._failed) return false;
  if (m._tempId != null && String(m.id) === String(m._tempId)) return false;
  const at = sentAt(m);
  return Number.isFinite(at) && now - at <= RECENT_MS;
}

export function mediaWaitEndsAt(m: OFMessage): number {
  return sentAt(m) + RETRY_AT_MS[RETRY_AT_MS.length - 1] + 5_000;
}

function waiting(list: OFMessage[] | undefined, now: number): OFMessage[] {
  return (list ?? []).filter((m) => m.media?.length && inMediaWait(m, now) && m.media.some(mediaProcessing));
}

export function processingKey(list: OFMessage[] | undefined, now: number): string {
  return waiting(list, now).map((m) => String(m.id)).join(",");
}

export function nextRetryDelay(newestAt: number, now: number): number | null {
  const at = RETRY_AT_MS.find((off) => newestAt + off > now);
  return at == null ? null : newestAt + at - now;
}

export function useMediaReadyRetry(
  chat: string, list: OFMessage[] | undefined, fetchedAt: number, refetch: () => unknown,
): void {
  const pending = waiting(list, fetchedAt);
  const newestAt = pending.length ? Math.max(...pending.map(sentAt)) : null;
  useEffect(() => {
    if (newestAt == null) return;
    let t: ReturnType<typeof setTimeout> | undefined;
    const arm = () => {
      const delay = nextRetryDelay(newestAt, Date.now());
      if (delay == null) return;
      t = setTimeout(() => { void refetch(); arm(); }, delay);
    };
    arm();
    return () => clearTimeout(t);
  }, [chat, newestAt, refetch]);
}
