import { persistJSON, readJSON } from "./persist";

import type { AuthedUserDTO } from "@/contexts/UserContext";

// `chatterly:` prefix is load-bearing: wipeIdentityStorage() sweeps it on every identity flip, so no snapshot outlives its principal.
export const AUTH_SNAPSHOT_KEY = "chatterly:auth-snapshot:v1";
const SNAPSHOT_TTL_MS = 3 * 24 * 60 * 60 * 1000;
const AUTH_SNAPSHOT_REFRESH_MS = 6 * 60 * 60 * 1000;

export interface AuthSnapshot {
  at: number;
  user: AuthedUserDTO;
}

export function readAuthSnapshotRecord(): AuthSnapshot | null {
  const parsed = readJSON<AuthSnapshot>(AUTH_SNAPSHOT_KEY);
  if (!parsed || typeof parsed.at !== "number") return null;
  if (parsed.at < Date.now() - SNAPSHOT_TTL_MS) return null;
  const u = parsed.user;
  if (!u || typeof u.user_id !== "string" || !u.user_id) return null;
  // An overlay is never written; treat one as corrupt rather than paint it.
  if (u.impersonating) return null;
  return { at: parsed.at, user: u };
}

export function writeAuthSnapshot(user: AuthedUserDTO | null): void {
  // Server-confirmed principals only; a stale impersonation overlay would misreport who the founder acts as.
  if (!user || !user.user_id || user.impersonating) {
    clearAuthSnapshot();
    return;
  }
  const prev = readAuthSnapshotRecord();
  if (prev && Date.now() - prev.at < AUTH_SNAPSHOT_REFRESH_MS && JSON.stringify(prev.user) === JSON.stringify(user)) return;
  persistJSON(AUTH_SNAPSHOT_KEY, { at: Date.now(), user } satisfies AuthSnapshot);
}

export function clearAuthSnapshot(): void {
  if (typeof window === "undefined") return;
  try {
    if (window.localStorage.getItem(AUTH_SNAPSHOT_KEY) !== null) {
      window.localStorage.removeItem(AUTH_SNAPSHOT_KEY);
    }
  } catch { }
}

const AUTH_CHANGE_CHANNEL = "chatterly-auth-v1";
const AUTH_TAB_ID = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

export function broadcastAuthChange(from: string = AUTH_TAB_ID): void {
  if (typeof window === "undefined" || typeof BroadcastChannel !== "function") return;
  try {
    const ch = new BroadcastChannel(AUTH_CHANGE_CHANNEL);
    ch.postMessage({ type: "auth-changed", from });
    ch.close();
  } catch { }
}

export function onAuthChange(cb: () => void): () => void {
  if (typeof window === "undefined" || typeof BroadcastChannel !== "function") return () => {};
  try {
    const ch = new BroadcastChannel(AUTH_CHANGE_CHANNEL);
    ch.onmessage = (ev: MessageEvent) => {
      const msg = ev.data as { type?: unknown; from?: unknown } | null;
      if (msg?.type === "auth-changed" && msg.from !== AUTH_TAB_ID) cb();
    };
    return () => {
      try { ch.close(); } catch { }
    };
  } catch {
    return () => {};
  }
}
