import { toUtcIso } from "@/lib/threadCache";

export const ALERT_FRESH_MS = 5 * 60_000;

export function alertFresh(at: unknown, now = Date.now()): boolean {
  const ms = typeof at === "number" ? at
    : typeof at === "string" && at.trim() ? Date.parse(toUtcIso(at)) : NaN;
  return Number.isFinite(ms) && Math.abs(now - ms) <= ALERT_FRESH_MS;
}
