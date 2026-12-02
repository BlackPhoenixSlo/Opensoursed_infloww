import { useSyncExternalStore } from "react";

import { relayOffset } from "@/lib/ageClock";
import { useRelayUpdating } from "@/lib/relayUpdating";

export const DONE_TOAST_MS = 8_000;
export const LINGER_MS = 600_000;
export const BUILD_ID_PATH = "/api/build-id";

export type DeployNotice =
  | { phase: "idle" }
  | { phase: "pre"; until: number; total: number; open: boolean }
  | { phase: "down" }
  | { phase: "done"; reload: boolean };

export type DeployNoticeAction =
  | { type: "announce"; until: number; total: number; now: number }
  | { type: "ok" }
  | { type: "expire" }
  | { type: "down" }
  | { type: "back"; buildChanged: boolean }
  | { type: "close" };

export const NOTICE_IDLE: DeployNotice = { phase: "idle" };
const DOWN: DeployNotice = { phase: "down" };

export function deployNoticeReducer(s: DeployNotice, a: DeployNoticeAction): DeployNotice {
  switch (a.type) {
    case "announce":
      if (s.phase === "down" || a.until <= a.now) return s;
      if (s.phase === "pre" && s.until === a.until) return s;
      return { phase: "pre", until: a.until, total: a.total, open: s.phase === "pre" ? s.open : true };
    case "ok":
      return s.phase === "pre" && s.open ? { ...s, open: false } : s;
    case "expire":
      return s.phase === "pre" ? NOTICE_IDLE : s;
    case "down":
      return s.phase === "down" ? s : DOWN;
    case "back":
      return s.phase === "down" ? { phase: "done", reload: a.buildChanged } : s;
    case "close":
      return s.phase === "done" ? NOTICE_IDLE : s;
  }
}

export type Link = { updating: boolean; live: boolean; wasLive: boolean };

export function linkStep(s: DeployNotice, l: Link): "down" | "back" | null {
  if (s.phase === "down") return !l.updating && (l.live || !l.wasLive) ? "back" : null;
  if (l.updating) return "down";
  return s.phase === "pre" && l.wasLive && !l.live ? "down" : null;
}

export function fromFrame(e: unknown, now = Date.now(), offset = relayOffset()): DeployNoticeAction | null {
  const body = (e as { deploy_notice?: { deadline_ts?: unknown; set_at?: unknown } } | null)?.deploy_notice;
  const deadline = Number(body?.deadline_ts);
  const setAt = Number(body?.set_at);
  if (!Number.isFinite(deadline) || !Number.isFinite(setAt)) return null;
  return { type: "announce", until: deadline * 1000 + offset, total: Math.max(0, deadline - setAt) * 1000, now };
}

export function fmtCountdown(ms: number): string {
  const sec = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
}

export async function buildChanged(fetchFn: typeof fetch = fetch): Promise<boolean> {
  const mine = process.env.NEXT_PUBLIC_BUILD_ID;
  if (!mine) return false;
  try {
    const r = await fetchFn(BUILD_ID_PATH, { cache: "no-store", signal: AbortSignal.timeout(4_000) });
    if (!r.ok) return true;
    const id = (await r.json() as { id?: unknown }).id;
    return typeof id === "string" && id !== "" && id !== mine;
  } catch {
    return true;
  }
}

let state: DeployNotice = NOTICE_IDLE;
const listeners = new Set<() => void>();

export function dispatchDeployNotice(a: DeployNoticeAction): void {
  const next = deployNoticeReducer(state, a);
  if (next === state) return;
  state = next;
  listeners.forEach((l) => l());
}

export const deployNotice = (): DeployNotice => state;

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export function useDeployNotice(): DeployNotice {
  return useSyncExternalStore(subscribe, deployNotice, () => NOTICE_IDLE);
}

export function useUpdatingBanner(): boolean {
  const updating = useRelayUpdating();
  const n = useDeployNotice();
  return updating || n.phase === "down" || (n.phase === "pre" && !n.open);
}

export function resetDeployNotice(): void {
  state = NOTICE_IDLE;
  listeners.forEach((l) => l());
}
