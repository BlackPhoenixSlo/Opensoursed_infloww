"use client";

import { fanIdFromParam, sameUserId, type FanId } from "@/lib/fanId";
import {
  GROUP_HEARTBEAT_TTL_MS, GROUP_TAB_KEY_PREFIX, LOCKED_HEARTBEAT,
  cleanGroupTab, cleanSlots, isGroupSlot, listOf, liveGroupTabs, readAllLiveGroupTabs, removeGroupTabRegistry,
  type GroupSlot, type GroupTabRegistry,
} from "./groupTabsRead";
export {
  GROUP_HEARTBEAT_TTL_MS, GROUP_TAB_KEY_PREFIX, LOCKED_HEARTBEAT,
  cleanGroupTab, cleanSlots, isGroupSlot, listOf, liveGroupTabs, readAllLiveGroupTabs, removeGroupTabRegistry,
  type GroupSlot, type GroupTabRegistry,
};


export const GROUP_CHANNEL_NAME = "chatterly-group";
export const GROUP_WINDOW_NAME = "chatterly-group-tab";
export const GROUP_HEARTBEAT_MS = 2000;
export const GROUP_SLOT_CAP = 8;
// Absorbs a near-simultaneous cold-start spawn from another source tab.
const SPAWN_DEFER_MS = 60;
const ADD_ACK_TIMEOUT_MS = 400;
const LOCK_HANDOVER_MS = 500;

export function sameSlot(a: GroupSlot, b: GroupSlot): boolean {
  return a.accountId === b.accountId && sameUserId(a.fanId, b.fanId);
}

export type GroupChannelMessage =
  | { type: "add"; tabId: string; reqId: string; accountId: string; fanId: FanId }
  | { type: "add-ack"; tabId: string; reqId: string; ok: boolean }
  | { type: "replace"; tabId: string; reqId: string; slots: GroupSlot[] }
  | { type: "focus"; tabId: string }
  | { type: "claim"; tabId: string; spawnToken: string };

export type ReceivedGroupMessage =
  | Exclude<GroupChannelMessage, { type: "add" } | { type: "replace" }>
  | { type: "add"; tabId: string; reqId: string; accountId: unknown; fanId: unknown }
  | { type: "replace"; tabId: string; reqId: string; slots: readonly unknown[] };

const str = (v: unknown): v is string => typeof v === "string";

export function cleanGroupMessage(x: unknown): ReceivedGroupMessage | null {
  if (!x || typeof x !== "object") return null;
  const m = x as Record<string, unknown>;
  if (!str(m.tabId)) return null;
  const tabId = m.tabId;
  switch (m.type) {
    case "add":
      return str(m.reqId) ? { type: "add", tabId, reqId: m.reqId, accountId: m.accountId, fanId: m.fanId } : null;
    case "replace":
      return str(m.reqId) ? { type: "replace", tabId, reqId: m.reqId, slots: listOf(m.slots) } : null;
    case "add-ack":
      return str(m.reqId) ? { type: "add-ack", tabId, reqId: m.reqId, ok: m.ok === true } : null;
    case "focus":
      return { type: "focus", tabId };
    case "claim":
      return str(m.spawnToken) ? { type: "claim", tabId, spawnToken: m.spawnToken } : null;
    default:
      return null;
  }
}

export const GROUP_REPLACE_EVENT = "chatterly:group-replace";

export function holdGroupTabLock(tabId: string, newTabId: () => string, onSettled: (held: boolean) => void): () => void {
  if (typeof navigator === "undefined" || !navigator.locks) {
    onSettled(false);
    return () => {};
  }
  const stop = new AbortController();
  const hold = (id: string, options: LockOptions) => navigator.locks.request(GROUP_TAB_KEY_PREFIX + id, options, (lock) => {
    if (!lock || stop.signal.aborted) return;
    onSettled(true);
    return new Promise<void>((release) => stop.signal.addEventListener("abort", () => release()));
  });
  const claim = async () => {
    await hold(tabId, { ifAvailable: true });
    if (stop.signal.aborted) return;
    // Taken: by this tab's old page for a moment after a reload, or for good by the tab this one was duplicated from (sessionStorage is copied).
    try {
      await hold(tabId, { signal: AbortSignal.timeout(LOCK_HANDOVER_MS) });
    } catch (e) {
      if ((e as DOMException).name !== "TimeoutError") throw e;
    }
    if (!stop.signal.aborted) await hold(newTabId(), {});
  };
  claim().catch(() => { if (!stop.signal.aborted) onSettled(false); });
  return () => stop.abort();
}

export function writeGroupTabRegistry(tabId: string, createdAt: number, slots: GroupSlot[], heartbeat = Date.now()): void {
  if (typeof window === "undefined") return;
  try {
    const r: GroupTabRegistry = { tabId, createdAt, heartbeat, slots };
    const row = JSON.stringify(r);
    if (window.localStorage.getItem(GROUP_TAB_KEY_PREFIX + tabId) === row) return;
    window.localStorage.setItem(GROUP_TAB_KEY_PREFIX + tabId, row);
  } catch { }
}

export function hasGroupTabRegistry(tabId: string): boolean {
  try { return window.localStorage.getItem(GROUP_TAB_KEY_PREFIX + tabId) !== null; } catch { return true; }
}

let groupRef: { tabId: string | null; spawnToken: string | null; win: Window } | null = null;

let sourceChannel: BroadcastChannel | null = null;
const pendingAcks = new Map<string, (ok: boolean) => void>();

function ensureSourceChannel(): BroadcastChannel | null {
  if (typeof window === "undefined") return null;
  if (sourceChannel) return sourceChannel;
  try {
    sourceChannel = new BroadcastChannel(GROUP_CHANNEL_NAME);
    sourceChannel.onmessage = (e: MessageEvent<unknown>) => {
      const msg = cleanGroupMessage(e.data);
      if (!msg) return;
      if (msg.type === "add-ack") {
        const resolver = pendingAcks.get(msg.reqId);
        if (resolver) {
          pendingAcks.delete(msg.reqId);
          resolver(msg.ok);
        }
        return;
      }
      if (msg.type === "claim") {
        if (groupRef && groupRef.spawnToken && groupRef.spawnToken === msg.spawnToken) {
          groupRef.tabId = msg.tabId;
        }
        return;
      }
    };
  } catch {
    sourceChannel = null;
  }
  return sourceChannel;
}

function broadcast(msg: GroupChannelMessage): void {
  const ch = ensureSourceChannel();
  if (!ch) return;
  try { ch.postMessage(msg); } catch { }
}

export type OpenGroupResult =
  | { kind: "broadcast" }
  | { kind: "focused" }
  | { kind: "opened" }
  | { kind: "self" };

function tryFocusGroupTab(tabId: string): void {
  // Held window ref is only safe when known to belong to the target tab; else broadcast focus.
  if (groupRef && !groupRef.win.closed && groupRef.tabId === tabId) {
    try { groupRef.win.focus(); } catch { }
  }
  broadcast({ type: "focus", tabId });
}

type GroupAsk = { type: "add"; accountId: string; fanId: FanId } | { type: "replace"; slots: GroupSlot[] };

function askGroupTab(tabId: string, ask: GroupAsk): Promise<boolean> {
  const reqId = genReqId();
  const ack = new Promise<boolean>((resolve) => {
    pendingAcks.set(reqId, resolve);
    window.setTimeout(() => {
      if (!pendingAcks.delete(reqId)) return;
      // A frozen tab keeps its lock. Without its row it counts as dead, and on waking it yields its fans to whoever took them.
      removeGroupTabRegistry(tabId);
      resolve(false);
    }, ADD_ACK_TIMEOUT_MS);
  });
  broadcast({ ...ask, tabId, reqId });
  tryFocusGroupTab(tabId);
  return ack;
}

function genReqId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function spawnGroupTab(accountId: string, fanId: FanId, overflow: boolean): void {
  const spawnToken = genReqId();
  const url = `/group?add=${encodeURIComponent(accountId)}:${fanId}&spawn=${encodeURIComponent(spawnToken)}`;
  // Listen before spawning: the new tab's `claim` may arrive before any later broadcast opens the channel.
  ensureSourceChannel();
  if (overflow) {
    const win = window.open(url, "_blank");
    if (win) groupRef = { tabId: null, spawnToken, win };
  } else {
    const win = window.open(url, GROUP_WINDOW_NAME);
    if (win) groupRef = { tabId: null, spawnToken, win };
  }
}

function encodeSlots(slots: GroupSlot[]): string {
  return slots.map((s) => `${encodeURIComponent(s.accountId)}:${s.fanId}`).join(",");
}

// Parse ids as text: Number() truncates Fansly snowflakes to a ghost id.
export function parseSlotsParam(raw: string): GroupSlot[] {
  const out: GroupSlot[] = [];
  for (const part of raw.split(",")) {
    const idx = part.lastIndexOf(":");
    if (idx <= 0) continue;
    const accountId = decodeURIComponent(part.slice(0, idx));
    const fanId = fanIdFromParam(part.slice(idx + 1));
    if (!accountId || fanId == null) continue;
    const slot = { accountId, fanId };
    if (out.some((s) => sameSlot(s, slot))) continue;
    out.push(slot);
  }
  return out.slice(0, GROUP_SLOT_CAP);
}

export async function openGroupTabWithSlots(slots: GroupSlot[]): Promise<OpenGroupResult> {
  if (typeof window === "undefined") return { kind: "opened" };
  const wanted = slots.slice(0, GROUP_SLOT_CAP);
  if (wanted.length === 0) return { kind: "self" };

  if (window.location?.pathname === "/group") {
    window.dispatchEvent(new CustomEvent(GROUP_REPLACE_EVENT, { detail: { slots: wanted } }));
    return { kind: "self" };
  }

  const live = (await liveGroupTabs()).sort((a, b) => b.heartbeat - a.heartbeat);
  const target = live[0];
  if (target && await askGroupTab(target.tabId, { type: "replace", slots: wanted })) return { kind: "broadcast" };

  const spawnToken = genReqId();
  ensureSourceChannel();
  const url = `/group?slots=${encodeSlots(wanted)}&spawn=${encodeURIComponent(spawnToken)}`;
  const win = window.open(url, GROUP_WINDOW_NAME);
  if (win) groupRef = { tabId: null, spawnToken, win };
  return { kind: "opened" };
}

export async function openGroupTab(accountId: string, fanId: FanId): Promise<OpenGroupResult> {
  if (typeof window === "undefined") return { kind: "opened" };

  if (typeof window.location !== "undefined" &&
      window.location.pathname === "/group") {
    return { kind: "self" };
  }

  const live = await liveGroupTabs();

  const owner = live.find((t) => t.slots.some((s) => sameSlot(s, { accountId, fanId })));
  if (owner) {
    if (await askGroupTab(owner.tabId, { type: "add", accountId, fanId })) return { kind: "focused" };
    spawnGroupTab(accountId, fanId, true);
    return { kind: "opened" };
  }

  const withRoom = live
    .filter((t) => t.slots.length < GROUP_SLOT_CAP)
    .sort((a, b) => b.heartbeat - a.heartbeat);
  const target = withRoom[0];
  if (target) {
    if (await askGroupTab(target.tabId, { type: "add", accountId, fanId })) return { kind: "broadcast" };
    spawnGroupTab(accountId, fanId, true);
    return { kind: "opened" };
  }

  if (live.length === 0) {
    await new Promise<void>((r) => window.setTimeout(r, SPAWN_DEFER_MS));
    const recheck = await liveGroupTabs();
    if (recheck.length > 0) {
      return openGroupTab(accountId, fanId);
    }
  }

  spawnGroupTab(accountId, fanId, live.length > 0);
  return { kind: "opened" };
}
