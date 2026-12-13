import { readAllLiveGroupTabs } from "./groupChannel";
import { registerIdentityReset } from "./identityReset";

export const STORAGE_LRU_PREFIX = "chatterly:lru:";
const OPEN_FAN_CHANNEL = "chatterly-open-fans-v1";
const PEERS_MAX = 32;

const TAB_ID = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
const localFans = new Map<string, number>();
const peerFans = new Map<string, string[]>();
let openFanCh: BroadcastChannel | null = null;
let pageHideOff: (() => void) | null = null;
let openPostQueued = false;
let lastPostedFans = "";

type OpenFanMsg =
  | { type: "who"; tab: string }
  | { type: "open"; tab: string; fans: string[] }
  | { type: "bye"; tab: string };

function postOpenFan(msg: OpenFanMsg): void {
  if (!openFanCh) return;
  try { openFanCh.postMessage(msg); } catch { }
}

function ensureOpenFanChannel(): void {
  if (openFanCh || typeof window === "undefined" || typeof BroadcastChannel !== "function") return;
  try {
    const ch = new BroadcastChannel(OPEN_FAN_CHANNEL);
    ch.onmessage = (ev: MessageEvent) => {
      const msg = ev.data as OpenFanMsg | null;
      if (!msg || typeof msg !== "object" || msg.tab === TAB_ID) return;
      if (msg.type === "who") {
        if (localFans.size > 0) postOpenFan({ type: "open", tab: TAB_ID, fans: [...localFans.keys()] });
      } else if (msg.type === "open" && Array.isArray(msg.fans)) {
        const clean = msg.fans.filter((s): s is string => typeof s === "string").slice(0, 32);
        peerFans.delete(msg.tab);
        if (clean.length > 0) {
          peerFans.set(msg.tab, clean);
          while (peerFans.size > PEERS_MAX) {
            const old = peerFans.keys().next().value;
            if (old === undefined) break;
            peerFans.delete(old);
          }
        }
      } else if (msg.type === "bye") {
        peerFans.delete(msg.tab);
      }
    };
    openFanCh = ch;
    const onHide = () => closeOpenFanChannel();
    window.addEventListener("pagehide", onHide);
    pageHideOff = () => {
      window.removeEventListener("pagehide", onHide);
      pageHideOff = null;
    };
    postOpenFan({ type: "who", tab: TAB_ID });
  } catch {
    openFanCh = null;
  }
}

export function closeOpenFanChannel(): void {
  if (openFanCh) {
    postOpenFan({ type: "bye", tab: TAB_ID });
    try { openFanCh.close(); } catch { }
    openFanCh = null;
  }
  pageHideOff?.();
  peerFans.clear();
  openPostQueued = false;
  lastPostedFans = "";
}

function scheduleOpenFanBroadcast(): void {
  if (openPostQueued) return;
  openPostQueued = true;
  queueMicrotask(() => {
    openPostQueued = false;
    const fans = [...localFans.keys()];
    const sig = fans.length <= 1 ? (fans[0] ?? "") : [...fans].sort().join("\0");
    if (sig === lastPostedFans) return;
    lastPostedFans = sig;
    postOpenFan({ type: "open", tab: TAB_ID, fans });
  });
}

export function registerOpenFan(accountId: string | null, fanId: string | number | null): () => void {
  if (!accountId || fanId == null) return () => {};
  ensureOpenFanChannel();
  const slot = `${accountId}:${fanId}`;
  const prev = localFans.get(slot) ?? 0;
  localFans.set(slot, prev + 1);
  if (prev === 0) scheduleOpenFanBroadcast();
  let released = false;
  return () => {
    if (released) return;
    released = true;
    const next = (localFans.get(slot) ?? 0) - 1;
    if (next > 0) {
      localFans.set(slot, next);
    } else {
      localFans.delete(slot);
      scheduleOpenFanBroadcast();
    }
  };
}

function collectOpenFanSlots(useWindowStorage: boolean): Set<string> {
  const slots = new Set<string>(localFans.keys());
  for (const list of peerFans.values()) {
    for (const s of list) slots.add(s);
  }
  if (useWindowStorage) {
    for (const tab of readAllLiveGroupTabs()) {
      for (const s of tab.slots) slots.add(`${s.accountId}:${s.fanId}`);
    }
  }
  return slots;
}

const lruIndexKey = (prefix: string) => `${STORAGE_LRU_PREFIX}${prefix}`;

function readOrder(storage: Storage, prefix: string): string[] {
  try {
    const raw = storage.getItem(lruIndexKey(prefix));
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    const seen = new Set<string>();
    const out: string[] = [];
    for (const item of parsed) {
      if (typeof item === "string" && !seen.has(item)) {
        seen.add(item);
        out.push(item);
      }
    }
    return out;
  } catch {
    return [];
  }
}

function writeOrder(storage: Storage, prefix: string, order: string[], cap: number): void {
  try {
    const trimmed = order.length > cap ? order.slice(order.length - cap) : order;
    storage.setItem(lruIndexKey(prefix), JSON.stringify(trimmed));
  } catch { }
}

export function touchStorageKey(
  prefix: string,
  key: string,
  cap: number,
  storage: Storage | null = typeof window !== "undefined" ? window.localStorage : null,
): void {
  if (!storage || cap <= 0 || !key.startsWith(prefix)) return;
  const suffix = key.slice(prefix.length);
  const order = readOrder(storage, prefix).filter((s) => s !== suffix);
  order.push(suffix);
  writeOrder(storage, prefix, order, cap);
}

export interface TrimStorageOptions {
  canEvict?: (key: string, storage: Storage) => boolean;
}

export function trimStoragePrefix(
  prefix: string,
  keepKey: string,
  cap: number,
  storage: Storage | null = typeof window !== "undefined" ? window.localStorage : null,
  opts?: TrimStorageOptions,
): number {
  if (!storage || cap <= 0) return 0;
  try {
    const keepSuffix = keepKey.startsWith(prefix) ? keepKey.slice(prefix.length) : null;
    let order = readOrder(storage, prefix);
    if (keepSuffix !== null) {
      order = order.filter((s) => s !== keepSuffix);
      order.push(keepSuffix);
    }

    const keys: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const k = storage.key(i);
      if (k && k.startsWith(prefix)) keys.push(k);
    }

    let removed = 0;
    if (keys.length > cap) {
      const useWin = typeof window !== "undefined" && storage === window.localStorage;
      const openSlots = collectOpenFanSlots(useWin);
      const rank = new Map<string, number>();
      for (let i = 0; i < order.length; i++) rank.set(order[i], i + 1);

      const candidates = keys
        .filter((k) => {
          if (k === keepKey) return false;
          const suffix = k.slice(prefix.length);
          if (openSlots.has(suffix)) return false;
          if (opts?.canEvict && !opts.canEvict(k, storage)) return false;
          return true;
        })
        .sort((x, y) => (rank.get(x.slice(prefix.length)) ?? 0) - (rank.get(y.slice(prefix.length)) ?? 0));

      const drop = keys.length - cap;
      const dropped = new Set<string>();
      for (let i = 0; i < drop && i < candidates.length; i++) {
        const k = candidates[i];
        storage.removeItem(k);
        dropped.add(k.slice(prefix.length));
        removed += 1;
      }
      if (dropped.size > 0) order = order.filter((s) => !dropped.has(s));
    }

    const liveSet = new Set(keys.map((k) => k.slice(prefix.length)));
    order = order.filter((s) => liveSet.has(s));
    writeOrder(storage, prefix, order, cap);
    return removed;
  } catch {
    return 0;
  }
}

export function resetStoragePrefixOrder(): void {
  localFans.clear();
  closeOpenFanChannel();
}

if (typeof window !== "undefined") ensureOpenFanChannel();
registerIdentityReset(resetStoragePrefixOrder);
