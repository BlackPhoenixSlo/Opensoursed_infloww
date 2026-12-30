"use client";


import { useSyncExternalStore } from "react";
import { useQuery, useQueryClient, type Query, type QueryClient } from "@tanstack/react-query";

import { useAccountCan } from "@/hooks/useAccountRow";
import { eventBus } from "@/lib/events";
import { scheduleDeferredNotify, scheduleStoreNotify } from "@/lib/frameNotify";
import { relay, type OFUserMini } from "@/lib/relay";
import { fanIdFromParam, type FanId } from "@/lib/fanId";
import type { DiscountFan } from "@/lib/fanDiscount";

export const OF_USER_STALE_MS = 5 * 60_000;

export interface OFSubscribedOnData {
  price?: number;
  currency?: string | null;
  newPrice?: number;
  regularPrice?: number;
  subscribePrice?: number;
  subscribeAt?: string | null;
  expiredAt?: string | null;
  renewedAt?: string | null;
  status?: string | null;
  isMuted?: boolean;
  unsubscribeReason?: string | null;
  duration?: string | null;
  tipsSumm?: number;
  subscribesSumm?: number;
  messagesSumm?: number;
  postsSumm?: number;
  streamsSumm?: number;
  totalSumm?: number;
  discountPercent?: number | null;
  discountPeriod?: number | null;
}

export interface OFListState {
  id: string | number;
  type: string;
  name?: string;
  hasUser?: boolean;
  canAddUser?: boolean;
  cannotAddUserReason?: string | null;
}

export interface OFUser extends DiscountFan {
  id?: number;
  name?: string;
  username?: string;
  avatar?: string | null;
  lastSeen?: string | null;
  displayName?: string | null;
  notice?: string | null;
  subscribedOnData?: OFSubscribedOnData;
  listsStates?: OFListState[];
  // Native OF restrict: the fan can type but OF stops messages reaching us; distinct from our DB-only automation skip_list.
  isRestricted?: boolean;
  canRestrict?: boolean;
  canReceiveChatMessage?: boolean;
  [k: string]: unknown;
}

export type OFUserName = Omit<OFUserMini, "isRestricted" | "needsHuman" | "autoRenewOff">
  & { lastSeen?: string | null;
    enrichedAt?: number };

const NAME_FIELDS = [
  "id", "name", "username", "avatar", "customNickname", "displayName", "notice", "lastSeen", "isVerified",
] as const satisfies ReadonlyArray<keyof OFUserName>;

export function ofUserFullKey(accountId: string, fanId: FanId) {
  return [...ofUserNameKey(accountId, fanId), "full"];
}

type Avatars = { avatar?: string | null; avatarThumbs?: { c50?: string; c144?: string } };

export function avatarThumb(u: Avatars): string | null {
  return u.avatarThumbs?.c50 || u.avatarThumbs?.c144 || u.avatar || null;
}

export function ofUserQuery<T>(accountId: string, fanId: FanId, priority?: "background") {
  return {
    queryKey: ofUserFullKey(accountId, fanId),
    queryFn: async ({ client }: { client: QueryClient }): Promise<T> => {
      const u = await relay.get<T>(`/api/of/v2/users/${fanId}`, { accountId, priority });
      if (u && typeof u === "object") {
        const read = u as Partial<OFUserName> & Avatars;
        const names: Partial<OFUserName> = { displayName: null, notice: null };
        const take = <K extends keyof OFUserName>(k: K) => { if (read[k] !== undefined) names[k] = read[k]; };
        for (const k of NAME_FIELDS) take(k);
        if ("avatar" in read || "avatarThumbs" in read) names.avatar = avatarThumb(read);
        mergeOFUserName(client, accountId, fanId, names);
        return { ...u, displayName: names.displayName, notice: names.notice };
      }
      if (u === null) mergeOFUserName(client, accountId, fanId, { displayName: null, notice: null });
      return u;
    },
    staleTime: OF_USER_STALE_MS,
  };
}

interface UserListResp { [id: string]: OFUserMini & {
  avatarThumbs?: { c50?: string; c144?: string };
} }

// Privacy ids arrive as "10000001" from the shim and 10000001 from the relay: one key per fan.
export function ofUserNameKey(accountId: string, fanId: FanId) {
  return ["of-user", accountId, fanIdFromParam(String(fanId)) ?? fanId];
}

export function parseOfUserNameKey(key: readonly unknown[]): { aid: string; fanId: FanId } | null {
  const [head, aid, fanId] = key;
  if (key.length !== 3 || head !== "of-user" || typeof aid !== "string") return null;
  return typeof fanId === "number" || typeof fanId === "string" ? { aid, fanId } : null;
}

export function findOFUserByUsername(qc: QueryClient, accountId: string, username: string): OFUserName | undefined {
  const lower = username.toLowerCase();
  return qc.getQueryCache().find<OFUserName | null>({
    queryKey: ["of-user", accountId],
    exact: false,
    predicate: (q) => !!parseOfUserNameKey(q.queryKey) && (q.state.data as OFUserName | null)?.username?.toLowerCase() === lower,
  })?.state.data ?? undefined;
}

const enrichedAtSidecar = new WeakMap<object, { data: unknown; at: number }>();

export function ofUserEnrichedAt(qc: QueryClient, accountId: string, fanId: FanId): number | undefined {
  const q = qc.getQueryCache().find<OFUserName>({ queryKey: ofUserNameKey(accountId, fanId), exact: true });
  if (!q) return undefined;
  const side = enrichedAtSidecar.get(q);
  return side && side.data === q.state.data ? side.at : q.state.data?.enrichedAt;
}

export function mergeOFUserName(
  qc: QueryClient,
  accountId: string,
  fanId: FanId,
  fields: Partial<OFUserName> | ((prev: OFUserName | null | undefined) => Partial<OFUserName>),
) {
  const key = ofUserNameKey(accountId, fanId);
  const prev = qc.getQueryData<OFUserName | null>(key);
  const patch = typeof fields === "function" ? fields(prev) : fields;
  const q = qc.getQueryCache().find<OFUserName>({ queryKey: key, exact: true });
  if (prev && prev.id === fanId) {
    let same = true;
    for (const k of Object.keys(patch) as (keyof OFUserName)[]) {
      if (k === "enrichedAt") continue;
      if (!Object.is(prev[k], patch[k])) { same = false; break; }
    }
    if (same) {
      if (patch.enrichedAt !== undefined && q) {
        enrichedAtSidecar.set(q, { data: prev, at: patch.enrichedAt });
      }
      return;
    }
  }
  const side = q ? enrichedAtSidecar.get(q) : undefined;
  const sideAt = side && side.data === prev ? side.at : undefined;
  qc.setQueryData<OFUserName | null>(key, {
    id: fanId,
    ...prev,
    ...(sideAt !== undefined && patch.enrichedAt === undefined ? { enrichedAt: sideAt } : null),
    ...patch,
  });
}

export function ofUserNameQuery<T = OFUserName | null>(accountId: string, fanId: FanId) {
  const queryKey = ofUserNameKey(accountId, fanId);
  return {
    queryKey,
    queryFn: async ({ client }: { client: QueryClient }): Promise<T> => {
      const resp = await relay.get<UserListResp>(`/api/of/v2/users/list?ids=${fanId}&view=m`, { accountId });
      const prev = client.getQueryData<Record<string, unknown>>(queryKey);
      const u = resp?.[String(fanId)];
      if (!u) return (prev ?? null) as T;
      return {
        ...prev,
        id: fanId,
        name: u.name,
        username: u.username,
        avatar: avatarThumb(u),
        customNickname: u.customNickname ?? null,
        displayName: u.displayName ?? null,
        notice: u.notice ?? null,
      } as T;
    },
    staleTime: OF_USER_STALE_MS,
  };
}

export function cachedOFUserQuery<T = OFUserName | null>(accountId: string, fanId: FanId) {
  // The real fetcher, never a stub: an invalidation may run either observer's queryFn, and with none react-query logs errors every render.
  return { ...ofUserNameQuery<T>(accountId, fanId), enabled: false, staleTime: Infinity };
}

export function useOFUserNameMap(): ReadonlyMap<string, OFUserName> {
  const store = nameMapStore(useQueryClient());
  return useSyncExternalStore(store.subscribe, store.get, store.get);
}

interface NameMapStore {
  subscribe: (cb: () => void) => () => void;
  get: () => ReadonlyMap<string, OFUserName>;
}
const nameMapStores = new WeakMap<QueryClient, NameMapStore>();

const isNameKey = (k: readonly unknown[]) => k.length === 3 && k[0] === "of-user";
const nameMapKey = (k: readonly unknown[]) => `${String(k[1])}:${String(k[2])}`;

function nameMapStore(qc: QueryClient): NameMapStore {
  const existing = nameMapStores.get(qc);
  if (existing) return existing;
  const cache = qc.getQueryCache();
  const listeners = new Set<() => void>();
  let snapshot: Map<string, OFUserName> | null = null;
  const changed = new Map<string, Query>();
  let notifyQueued = false;
  let batchDirty = false;
  let offBatch: (() => void) | null = null;
  const flushBatch = () => {
    if (!batchDirty) return;
    batchDirty = false;
    listeners.forEach((l) => scheduleStoreNotify(l));
  };
  cache.subscribe((e) => {
    if (!isNameKey(e.query.queryKey)) return;
    const relevant =
      e.type === "added" || e.type === "removed" ||
      (e.type === "updated" && (e.action.type === "success" || e.action.type === "setState"));
    if (!relevant) return;
    if (listeners.size === 0) {
      snapshot = null;
      changed.clear();
      return;
    }
    if (snapshot) changed.set(nameMapKey(e.query.queryKey), e.query);
    if (eventBus?.inBatch?.() && offBatch) {
      batchDirty = true;
      return;
    }
    if (notifyQueued) return;
    notifyQueued = true;
    // Once per microtask: a cache event can fire mid-render of another component, where a listener's setState is a React error.
    scheduleDeferredNotify(() => {
      notifyQueued = false;
      listeners.forEach((l) => l());
    });
  });
  const store: NameMapStore = {
    subscribe(cb) {
      listeners.add(cb);
      if (!offBatch && eventBus?.onBatchEnd) offBatch = eventBus.onBatchEnd(flushBatch);
      return () => {
        listeners.delete(cb);
        if (listeners.size === 0) {
          offBatch?.();
          offBatch = null;
          batchDirty = false;
        }
      };
    },
    get() {
      if (!snapshot) {
        snapshot = new Map();
        for (const q of cache.findAll({ queryKey: ["of-user"] })) {
          const data = q.state.data as OFUserName | null | undefined;
          if (isNameKey(q.queryKey) && data) snapshot.set(nameMapKey(q.queryKey), data);
        }
      } else if (changed.size) {
        let next: Map<string, OFUserName> | null = null;
        for (const [key, q] of changed) {
          const raw = q.state.data as OFUserName | null | undefined;
          const data = raw && cache.get(q.queryHash) === q ? raw : undefined;
          if (snapshot.get(key) === data) continue;
          next ??= new Map(snapshot);
          if (data) next.set(key, data);
          else next.delete(key);
        }
        changed.clear();
        if (next) snapshot = next;
      }
      return snapshot;
    },
  };
  nameMapStores.set(qc, store);
  return store;
}

export function useCachedOFUser<T = OFUserName | null>(accountId: string, fanId: FanId): T | undefined {
  return useQuery<T>(cachedOFUserQuery<T>(accountId, fanId)).data;
}

export function useOFUser(accountId: string, fanId: FanId, enabled = true) {
  const profile = useAccountCan(accountId, "fan_profile");
  return useQuery<OFUser>({
    ...ofUserQuery<OFUser>(accountId, fanId),
    enabled: enabled && !!accountId && !!fanId,
    subscribed: profile === true,
    refetchOnWindowFocus: true,
    // Don't restore refetchOnMount: it puts a live OF /users/{id} on the user lane at every open. No send path reads this; a stale copy is only late.
    refetchOnMount: (q) => q.state.isInvalidated,
  });
}
