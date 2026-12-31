"use client";

import { isValidFanId, type FanId } from "@/lib/fanId";

export const GROUP_HEARTBEAT_TTL_MS = 6000;
export const GROUP_TAB_KEY_PREFIX = "chatterly:group-tab:";
// This row never goes stale: its tab is alive while it holds the Web Lock named like the row. MAX so a tab on an older build also reads it as live.
export const LOCKED_HEARTBEAT = Number.MAX_SAFE_INTEGER;

export interface GroupSlot { accountId: string; fanId: FanId }

export function isGroupSlot(x: unknown): x is GroupSlot {
  if (!x || typeof x !== "object") return false;
  const { accountId, fanId } = x as { accountId?: unknown; fanId?: unknown };
  return typeof accountId === "string" && accountId !== "" && isValidFanId(fanId);
}

export const listOf = (x: unknown): readonly unknown[] => (Array.isArray(x) ? x : []);

export function cleanSlots(x: unknown): GroupSlot[] {
  return listOf(x).filter(isGroupSlot).map((s) => ({ accountId: s.accountId, fanId: s.fanId }));
}

export interface GroupTabRegistry {
  tabId: string;
  createdAt: number;
  heartbeat: number;
  slots: GroupSlot[];
}

const str = (v: unknown): v is string => typeof v === "string";

export function cleanGroupTab(x: unknown, now: number): GroupTabRegistry | null {
  if (!x || typeof x !== "object") return null;
  const r = x as Record<string, unknown>;
  const { tabId, heartbeat, createdAt } = r;
  if (!str(tabId) || typeof heartbeat !== "number" || !Array.isArray(r.slots)) return null;
  if (now - heartbeat > GROUP_HEARTBEAT_TTL_MS) return null;
  return {
    tabId, heartbeat, slots: cleanSlots(r.slots),
    createdAt: typeof createdAt === "number" && createdAt > 0 ? createdAt : heartbeat,
  };
}

export function removeGroupTabRegistry(tabId: string): void {
  if (typeof window === "undefined") return;
  try { window.localStorage.removeItem(GROUP_TAB_KEY_PREFIX + tabId); } catch {}
}

function readRows(): GroupTabRegistry[] {
  if (typeof window === "undefined") return [];
  const out: GroupTabRegistry[] = [];
  const stale: string[] = [];
  try {
    const now = Date.now();
    for (let i = 0; i < window.localStorage.length; i++) {
      const key = window.localStorage.key(i);
      if (!key || !key.startsWith(GROUP_TAB_KEY_PREFIX)) continue;
      const raw = window.localStorage.getItem(key);
      if (!raw) {
        stale.push(key);
        continue;
      }
      try {
        const tab = cleanGroupTab(JSON.parse(raw) as unknown, now);
        if (tab) out.push(tab);
        else stale.push(key);
      } catch {
        stale.push(key);
      }
    }
    for (const key of stale) window.localStorage.removeItem(key);
  } catch { }
  return out;
}

let pruning = false;

export function readAllLiveGroupTabs(): GroupTabRegistry[] {
  const tabs = readRows();
  if (!pruning && tabs.some((t) => t.heartbeat === LOCKED_HEARTBEAT)) {
    pruning = true;
    void liveGroupTabs().finally(() => { pruning = false; });
  }
  return tabs;
}

const heldLockNames = async () => new Set((await navigator.locks.query()).held?.map((l) => l.name));

export async function holdsGroupTabLock(tabId: string): Promise<boolean> {
  try { return (await heldLockNames()).has(GROUP_TAB_KEY_PREFIX + tabId); } catch { return false; }
}

export async function liveGroupTabs(): Promise<GroupTabRegistry[]> {
  const tabs = readRows();
  if (!tabs.some((t) => t.heartbeat === LOCKED_HEARTBEAT)) return tabs;
  let held: Set<string | undefined>;
  try {
    held = await heldLockNames();
  } catch {
    return tabs;
  }
  return tabs.filter((t) => {
    if (t.heartbeat !== LOCKED_HEARTBEAT || held.has(GROUP_TAB_KEY_PREFIX + t.tabId)) return true;
    removeGroupTabRegistry(t.tabId);
    return false;
  });
}
