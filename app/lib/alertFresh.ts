import { relayNow } from "@/lib/ageClock";
import { toUtcIso } from "@/lib/threadCache";

export const ALERT_FRESH_MS = 5 * 60_000;
// A sale first caught by the 300 s slow purchase poll, with OF's createdAt cut to the minute, reads up to ~360 s old.
export const SALE_SOUND_FRESH_MS = 7 * 60_000;

export function alertFresh(at: unknown, now = relayNow(), windowMs = ALERT_FRESH_MS): boolean {
  const ms = typeof at === "number" ? at
    : typeof at === "string" && at.trim() ? Date.parse(toUtcIso(at)) : NaN;
  return Number.isFinite(ms) && Math.abs(now - ms) <= windowMs;
}

export function saleSoundFresh(at: unknown, now = relayNow()): boolean {
  return alertFresh(at, now, SALE_SOUND_FRESH_MS);
}
