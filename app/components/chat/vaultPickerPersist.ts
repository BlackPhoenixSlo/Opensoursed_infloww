import { noteStorageRead, trimStoragePrefix } from "@/lib/boundedStoragePrefix";
import type { FanId } from "@/lib/fanId";
import { isStatsSort } from "./vaultPickerStats";
import type { PickerFanState } from "./vaultPickerFilters";

export const MRU_CAP = 3;
export const VAULT_FAN_STORAGE_CAP = 200;
const VAULT_STATE_PREFIX = "chatterly:vault-state:";
const VAULT_MRU_PREFIX = "chatterly:vault-mru:";
const VAULT_COUNTS_PREFIX = "chatterly:vault-folder-counts:";
const VAULT_COUNTS_CAP = 50;

export function fanStateKey(accountId: string | null, fanId: FanId | null): string | null {
  if (!accountId || fanId == null) return null;
  return `${VAULT_STATE_PREFIX}${accountId}:${fanId}`;
}

export function fanMruKey(accountId: string | null, fanId: FanId | null): string | null {
  if (!accountId || fanId == null) return null;
  return `${VAULT_MRU_PREFIX}${accountId}:${fanId}`;
}

export function accountCountsKey(accountId: string | null): string | null {
  if (!accountId) return null;
  return `${VAULT_COUNTS_PREFIX}${accountId}`;
}

export function initialCapForScroll(scrollTop: number, step: number, maxCap = 240): number {
  if (!(scrollTop > 0) || step <= 0) return step;
  const rows = Math.ceil((scrollTop + 520) / 135);
  const needed = Math.ceil((rows * 6) / 12) * 12;
  return Math.min(maxCap, Math.max(step, needed));
}

export function loadFanState(accountId: string | null, fanId: FanId | null): PickerFanState | null {
  const k = fanStateKey(accountId, fanId);
  if (!k || typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(k);
    if (!raw) return null;
    noteStorageRead(VAULT_STATE_PREFIX, k);
    const parsed = JSON.parse(raw) as Partial<PickerFanState>;
    const scrollTop = typeof parsed.scrollTop === "number" && Number.isFinite(parsed.scrollTop) && parsed.scrollTop > 0
      ? Math.round(parsed.scrollTop)
      : undefined;
    return {
      listId: (typeof parsed.listId === "number" || typeof parsed.listId === "string")
        ? parsed.listId : null,
      sort: parsed.sort === "oldest" || isStatsSort(parsed.sort) ? parsed.sort : "newest",
      type:
        parsed.type === "photo" || parsed.type === "video" || parsed.type === "gif" || parsed.type === "audio"
          ? parsed.type
          : "all",
      ...(scrollTop != null ? { scrollTop } : {}),
    };
  } catch {
    return null;
  }
}

export function saveFanState(accountId: string | null, fanId: FanId | null, state: PickerFanState): boolean {
  const k = fanStateKey(accountId, fanId);
  if (!k || typeof window === "undefined") return false;
  try {
    window.localStorage.setItem(k, JSON.stringify(state));
    trimStoragePrefix(VAULT_STATE_PREFIX, k, VAULT_FAN_STORAGE_CAP);
    return true;
  } catch {
    return false;
  }
}

export function loadFanMru(accountId: string | null, fanId: FanId | null): FanId[] {
  const k = fanMruKey(accountId, fanId);
  if (!k || typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(k);
    if (!raw) return [];
    noteStorageRead(VAULT_MRU_PREFIX, k);
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((n): n is number => typeof n === "number").slice(0, MRU_CAP);
  } catch { return []; }
}

export function saveFanMru(accountId: string | null, fanId: FanId | null, mru: FanId[]): void {
  const k = fanMruKey(accountId, fanId);
  if (!k || typeof window === "undefined") return;
  try {
    window.localStorage.setItem(k, JSON.stringify(mru.slice(0, MRU_CAP)));
    trimStoragePrefix(VAULT_MRU_PREFIX, k, VAULT_FAN_STORAGE_CAP);
  } catch { }
}

export function nextMru(mru: FanId[], id: FanId, cap = MRU_CAP): FanId[] {
  return [id, ...mru.filter((x) => x !== id)].slice(0, cap);
}

export function loadAccountCounts(accountId: string | null): Record<string, number> {
  const k = accountCountsKey(accountId);
  if (!k || typeof window === "undefined") return {};
  try {
    const raw = window.localStorage.getItem(k);
    if (!raw) return {};
    noteStorageRead(VAULT_COUNTS_PREFIX, k);
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed as Record<string, number> : {};
  } catch { return {}; }
}

export function bumpAccountCount(accountId: string | null, folderId: FanId): void {
  const k = accountCountsKey(accountId);
  if (!k || typeof window === "undefined") return;
  try {
    const cur = loadAccountCounts(accountId);
    cur[String(folderId)] = (cur[String(folderId)] || 0) + 1;
    window.localStorage.setItem(k, JSON.stringify(cur));
    trimStoragePrefix(VAULT_COUNTS_PREFIX, k, VAULT_COUNTS_CAP);
  } catch { }
}
