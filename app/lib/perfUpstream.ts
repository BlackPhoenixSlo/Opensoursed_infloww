import type { FanId } from "@/lib/fanId";

export type Upstream = { upMs: number; upCalls: number; laneMs: number; signMs: number; dbMs?: number; serverMs?: number; rid?: string };

const ZERO: Upstream = { upMs: 0, upCalls: 0, laneMs: 0, signMs: 0 };
const KEEP = 200;
const notes = new Map<string, Upstream>();

export const chatUpKey = (accountId: string, fanId: FanId) => `chat:${accountId}:${String(fanId)}`;

export function parseServerTiming(header: string | null | undefined): Upstream | null {
  const dur: Record<string, number> = {};
  for (const part of (header ?? "").split(",")) {
    const m = /^\s*(up|upn|lane|sign|db|total);dur=(\d{1,9})\s*$/.exec(part);
    if (m) dur[m[1]] = Number(m[2]);
  }
  if (!("up" in dur && "upn" in dur)) return null;
  return {
    upMs: dur.up, upCalls: dur.upn, laneMs: dur.lane ?? 0, signMs: dur.sign ?? 0, ...("db" in dur ? { dbMs: dur.db } : {}),
    ...("total" in dur ? { serverMs: dur.total } : {}),
  };
}

export function foldUpstream(a: Upstream, b: Upstream): Upstream {
  const rid = a.rid == null || b.upMs > a.upMs ? b.rid ?? a.rid : a.rid;
  return {
    upMs: Math.max(a.upMs, b.upMs), upCalls: a.upCalls + b.upCalls,
    laneMs: Math.max(a.laneMs, b.laneMs), signMs: Math.max(a.signMs, b.signMs),
    ...(a.dbMs != null || b.dbMs != null ? { dbMs: Math.max(a.dbMs ?? 0, b.dbMs ?? 0) } : {}),
    ...(a.serverMs != null || b.serverMs != null ? { serverMs: Math.max(a.serverMs ?? 0, b.serverMs ?? 0) } : {}), ...(rid ? { rid } : {}),
  };
}

export function noteUpstream(keys: readonly string[] | undefined, header: string | null | undefined, rid?: string): void {
  const t = keys?.length ? parseServerTiming(header) : null;
  if (!t) return;
  for (const k of keys!) {
    if (!notes.has(k) && notes.size >= KEEP) notes.delete(notes.keys().next().value!);
    notes.set(k, foldUpstream(notes.get(k) ?? ZERO, rid ? { ...t, rid } : t));
  }
}

export function takeNoted(key: string): Upstream | null {
  const n = notes.get(key);
  notes.delete(key);
  return n ? { ...n } : null;
}

export function takeUpstream(key: string | null | undefined): Upstream | null {
  return key != null ? takeNoted(key) : null;
}
