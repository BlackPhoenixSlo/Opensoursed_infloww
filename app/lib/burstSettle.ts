export const BURST_SETTLE_MS = 250;
export const BURST_MAX_WAIT_MS = 1_000;

export interface BurstState {
  lastAt: number;
  count: number;
  deferStartedAt: number | null;
}

export const BURST_IDLE: BurstState = { lastAt: -Infinity, count: 0, deferStartedAt: null };

export type BurstDecision =
  | { kind: "flush"; next: BurstState }
  | { kind: "defer"; wait: number; next: BurstState };

export function burstWait(deferStartedAt: number, now: number): number {
  return Math.min(BURST_SETTLE_MS, Math.max(0, BURST_MAX_WAIT_MS - (now - deferStartedAt)));
}

export function burstStep(s: BurstState, now: number, leading = 1): BurstDecision {
  const fast = now - s.lastAt < BURST_SETTLE_MS;
  const capped = s.deferStartedAt !== null && now - s.deferStartedAt >= BURST_MAX_WAIT_MS;
  if (!capped && (s.deferStartedAt !== null || (fast && s.count >= leading))) {
    const startedAt = s.deferStartedAt ?? now;
    return { kind: "defer", wait: burstWait(startedAt, now), next: { lastAt: now, count: s.count, deferStartedAt: startedAt } };
  }
  return { kind: "flush", next: { lastAt: now, count: capped ? leading : fast ? s.count + 1 : 1, deferStartedAt: null } };
}

export function burstSettled(now: number, leading = 1): BurstState {
  return { lastAt: now, count: leading - 1, deferStartedAt: null };
}
