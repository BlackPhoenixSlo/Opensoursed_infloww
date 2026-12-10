export const NOTIFY_WARM_CAP = 3;
export const NOTIFY_WARM_WINDOW_MS = 10_000;
export const NOTIFY_CLAIMS_CAP = 500;

export type NotifyWarmAction = "none" | "thumbs" | "read";

export interface NotifyWarmInput {
  hidden: boolean;
  open: boolean;
  busy: boolean;
  cached: boolean;
  failed: boolean;
  thumbs: boolean;
  claimed: boolean;
}

export const warmClaimKey = (aid: string, fid: string | number, lastId?: string | number) =>
  `${aid}:${fid}:${lastId ?? ""}`;

export function notifyWarmAction(i: NotifyWarmInput): NotifyWarmAction {
  if (i.hidden || i.open || i.busy || i.claimed) return "none";
  if (i.cached) return i.thumbs ? "thumbs" : "none";
  return i.failed ? "none" : "read";
}

export function addClaim(claims: Set<string>, key: string, cap = NOTIFY_CLAIMS_CAP): void {
  claims.add(key);
  for (const old of claims) {
    if (claims.size <= cap) break;
    claims.delete(old);
  }
}

export type BurstLog = ReadonlyMap<string, readonly { fid: string; at: number }[]>;

export function admitBurst(
  log: BurstLog, aid: string, fid: string, now: number,
  cap = NOTIFY_WARM_CAP, windowMs = NOTIFY_WARM_WINDOW_MS,
): { log: BurstLog; admitted: boolean } {
  const recent = (log.get(aid) ?? []).filter((e) => now - e.at < windowMs);
  const next = new Map(log);
  if (recent.some((e) => e.fid === fid)) return { log: next.set(aid, recent), admitted: true };
  if (recent.length >= cap) return { log: next.set(aid, recent), admitted: false };
  return { log: next.set(aid, [...recent, { fid, at: now }]), admitted: true };
}
