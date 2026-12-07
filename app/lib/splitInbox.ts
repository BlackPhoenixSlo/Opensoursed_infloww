import { queryOptions } from "@tanstack/react-query";

import type { FanId } from "@/lib/fanId";
import { relay, type RelayContext } from "@/lib/relay";

export interface SplitInboxConfig {
  group_count: number;
  assignments: Record<string, number>;
  chatter_groups?: Record<string, number>;
}

export interface SplitInboxResponse {
  account_id: string;
  config: SplitInboxConfig;
  my_group?: number | null;
}

export function groupOf(fanId: FanId, config: SplitInboxConfig): number {
  const n = config.group_count;
  const id = String(fanId);
  const moved = config.assignments[id];
  if (Number.isInteger(moved) && moved >= 1 && moved <= n) return moved;
  if (!/^[0-9]+$/.test(id)) return 1;
  let r = 0;
  for (let i = 0; i < id.length; i++) r = (r * 10 + id.charCodeAt(i) - 48) % n;
  return r + 1;
}

export function lockedGroup(config: SplitInboxConfig | null, myGroup: number | null | undefined): number | null {
  if (!config || myGroup == null || config.group_count <= 1) return null;
  return myGroup >= 1 && myGroup <= config.group_count ? myGroup : null;
}

const BG_CTX: RelayContext = { priority: "background" };

export const splitInboxKey = (accountId: string | null) => ["split-inbox", accountId] as const;

export const splitInboxQueryOptions = (accountId: string | null) =>
  queryOptions({
    queryKey: splitInboxKey(accountId),
    enabled: accountId !== null,
    queryFn: () =>
      relay.get<SplitInboxResponse>(
        `/admin/split-inbox?account_id=${encodeURIComponent(accountId!)}`,
        BG_CTX,
      ),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });

export interface SplitInboxEdits {
  account_ids: string[];
  group_count?: number;
  chatter_groups?: Record<string, number | null>;
  assignments?: Record<string, number>;
  as_default?: boolean;
}

export type InboxSplit =
  | { status: "pending" }
  | { status: "error" }
  | { status: "success"; config: SplitInboxConfig };

export type SplitRead = InboxSplit & { myGroup: number | null };

export type InboxVerdict = "in" | "out" | "held";

export interface InboxGate {
  of: (accountId: string, fanId: FanId) => InboxVerdict;
  pending: ReadonlySet<string>;
  failed: ReadonlySet<string>;
}

export function inboxGate(
  picks: Readonly<Record<string, number | null>>,
  splits: ReadonlyMap<string, InboxSplit>,
): InboxGate {
  const pending = new Set<string>();
  const failed = new Set<string>();
  const configs = new Map<string, SplitInboxConfig>();
  for (const aid of Object.keys(picks)) {
    const split = splits.get(aid);
    if (!split || split.status === "pending") pending.add(aid);
    else if (split.status === "error") failed.add(aid);
    else configs.set(aid, split.config);
  }
  const of = (aid: string, fanId: FanId): InboxVerdict => {
    if (!Object.hasOwn(picks, aid)) return "in";
    const config = configs.get(aid);
    if (!config) return "held";
    const group = picks[aid];
    return group != null && groupOf(fanId, config) === group ? "in" : "out";
  };
  return { of, pending, failed };
}

export interface InboxScope {
  groupCount: number;
  locked: number | null;
  of: ((accountId: string, fanId: FanId) => boolean) | null;
  allLoaded: boolean;
  pending: ReadonlySet<string>;
  failed: ReadonlySet<string>;
}

export function inboxScope(splits: ReadonlyMap<string, SplitRead>, picked: number | null): InboxScope {
  const loaded = [...splits.values()].flatMap((s) => (s.status === "success" ? [s.config] : []));
  const groupCount = Math.max(1, ...loaded.map((c) => c.group_count));
  const locks = [...splits].map(([aid, s]) =>
    [aid, lockedGroup(s.status === "success" ? s.config : null, s.myGroup)] as const);
  const first = locks[0]?.[1] ?? null;
  const locked = locks.every(([, g]) => g === first) ? first : null;
  const selected = locked ?? picked;
  const picks: Record<string, number | null> = {};
  for (const [aid, lock] of locks) {
    const group = selected ?? lock;
    if (group != null) picks[aid] = lock == null || lock === group ? group : null;
  }
  const gate = inboxGate(picks, splits);
  const of = Object.keys(picks).length === 0
    ? null
    : (aid: string, fanId: FanId) => splits.has(aid) && gate.of(aid, fanId) === "in";
  return { groupCount, locked, of, allLoaded: loaded.length === splits.size, pending: gate.pending, failed: gate.failed };
}

export function pickedFans(
  stored: Readonly<Record<string, number>>, splits: ReadonlyMap<string, SplitRead>,
): (accountId: string, fanId: FanId) => boolean {
  const picks: Record<string, number> = {};
  for (const [aid, s] of splits) {
    if (s.status !== "success") continue;
    const g = lockedGroup(s.config, s.myGroup) ?? (Object.hasOwn(stored, aid) ? stored[aid] : null);
    if (g != null && s.config.group_count > 1 && g <= s.config.group_count) picks[aid] = g;
  }
  const gate = inboxGate(picks, splits);
  return (aid, fanId) => gate.of(aid, fanId) !== "out";
}
