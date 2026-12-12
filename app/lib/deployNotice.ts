import { useSyncExternalStore } from "react";

import { relayOffset } from "@/lib/ageClock";
import { cellMode } from "@/lib/cellFlag";
import { useCellsUpdating } from "@/lib/cellMap";
import { useRelayUpdating } from "@/lib/relayUpdating";

export const BUILD_ID_PATH = "/api/build-id";
const BUILD_POLL_MS = 15_000;

export type DeployNotice =
  | { phase: "idle"; until?: number }
  | { phase: "pre"; until: number; expires: number; total: number; open: boolean; countingDown: boolean }
  | { phase: "done"; until: number };

export type DeployNoticeAction =
  | { type: "announce"; until: number; expires: number; total: number; now: number }
  | { type: "ok" }
  | { type: "deadline"; until: number }
  | { type: "expire" | "buildChanged"; until: number }
  | { type: "close" }
  | { type: "stale"; now: number };

export const NOTICE_IDLE: DeployNotice = { phase: "idle" };

export function deployNoticeReducer(s: DeployNotice, a: DeployNoticeAction): DeployNotice {
  switch (a.type) {
    case "announce":
      if (a.expires <= a.now || a.until === s.until) return s;
      return {
        phase: "pre", until: a.until, expires: a.expires, total: a.total,
        countingDown: a.total > 0 && a.until > a.now,
        open: a.total > 0 && a.until > a.now && (s.phase !== "pre" || s.open),
      };
    case "ok":
      return s.phase === "pre" && s.open ? { ...s, open: false } : s;
    case "deadline":
      return s.phase === "pre" && s.until === a.until && s.countingDown
        ? { ...s, open: false, countingDown: false } : s;
    case "expire":
      return s.phase === "pre" && s.until === a.until ? { phase: "idle", until: s.until } : s;
    case "buildChanged":
      return s.phase === "pre" && s.until === a.until ? { phase: "done", until: s.until } : s;
    case "close":
      return s.phase === "done" ? { phase: "idle", until: s.until } : s;
    case "stale":
      return s.phase === "done" ? s : { phase: "done", until: s.until ?? a.now };
  }
}

export function fromFrame(e: unknown, now = Date.now(), offset = relayOffset()): DeployNoticeAction | null {
  const body = (e as { deploy_notice?: { deadline_ts?: unknown; set_at?: unknown; linger_s?: unknown } } | null)?.deploy_notice;
  const deadline = body?.deadline_ts;
  const setAt = body?.set_at;
  const linger = body?.linger_s ?? 0;
  if (typeof deadline !== "number" || typeof setAt !== "number" || typeof linger !== "number" ||
      ![deadline, setAt, linger].every(Number.isFinite) || linger < 0) return null;
  const until = deadline * 1000 + offset;
  return { type: "announce", until, expires: until + linger * 1000, total: Math.max(0, deadline - setAt) * 1000, now };
}

export function fmtCountdown(ms: number): string {
  const sec = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
}

export interface LiveBuild { id: string; staleReload: boolean }

export async function liveBuild(fetchFn: typeof fetch = fetch): Promise<LiveBuild | null> {
  try {
    const r = await fetchFn(BUILD_ID_PATH, { cache: "no-store", signal: AbortSignal.timeout(4_000) });
    if (!r.ok) return null;
    const body = await r.json() as { id?: unknown; staleReload?: unknown };
    if (typeof body.id !== "string" || body.id.trim() === "") return null;
    return { id: body.id, staleReload: body.staleReload !== false };
  } catch {
    return null;
  }
}

export async function buildChanged(fetchFn: typeof fetch = fetch): Promise<boolean> {
  const mine = process.env.NEXT_PUBLIC_BUILD_ID;
  if (!mine) return false;
  const live = await liveBuild(fetchFn);
  return live !== null && live.id !== mine;
}

export function pollDeployBuild(until: number, expires: number, dispatch = dispatchDeployNotice): () => void {
  let stopped = false;
  let timer: ReturnType<typeof setTimeout>;
  const poll = async () => {
    if (Date.now() >= expires) return;
    const changed = await buildChanged();
    if (stopped || Date.now() >= expires) return;
    if (changed) dispatch({ type: "buildChanged", until });
    else if (Date.now() + BUILD_POLL_MS < expires) timer = setTimeout(poll, BUILD_POLL_MS);
  };
  timer = setTimeout(poll, Math.max(0, until - Date.now()));
  return () => { stopped = true; clearTimeout(timer); };
}

let state: DeployNotice = NOTICE_IDLE;
const listeners = new Set<() => void>();

export function dispatchDeployNotice(a: DeployNoticeAction): void {
  const next = deployNoticeReducer(state, a);
  if (next === state) return;
  state = next;
  listeners.forEach((l) => l());
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export function useDeployNotice(): DeployNotice {
  return useSyncExternalStore(subscribe, () => state, () => NOTICE_IDLE);
}

export function useUpdatingBanner(): boolean {
  const relayDown = useRelayUpdating();
  const cellsDown = useCellsUpdating();
  const notice = useDeployNotice();
  if (cellMode()) return cellsDown === true;
  return relayDown || (notice.phase === "pre" && notice.countingDown && !notice.open);
}
