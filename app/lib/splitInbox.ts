import { queryOptions, type QueryClient } from "@tanstack/react-query";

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

export function fanInboxGroup(
  fanId: FanId | null | undefined,
  config: SplitInboxConfig | null | undefined,
): number | null {
  if (fanId == null || !config || config.group_count <= 1) return null;
  return groupOf(fanId, config);
}

export function lockedGroup(config: SplitInboxConfig | null, myGroup: number | null | undefined): number | null {
  if (!config || myGroup == null || config.group_count <= 1) return null;
  return myGroup >= 1 && myGroup <= config.group_count ? myGroup : null;
}

const BG_CTX: RelayContext = { priority: "background" };

export const splitInboxKey = (accountId: string | null) => ["split-inbox", accountId] as const;

export const readSplitInbox = (accountId: string) =>
  relay.get<SplitInboxResponse>(`/admin/split-inbox?account_id=${encodeURIComponent(accountId)}`, BG_CTX);

export const splitInboxQueryOptions = (accountId: string | null) =>
  queryOptions({
    queryKey: splitInboxKey(accountId),
    enabled: accountId !== null,
    queryFn: () => readSplitInbox(accountId!),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });

export const BUNDLE_JOIN_WAIT_MS = 0;

function isSplitInbox(body: unknown, accountId: string): body is SplitInboxResponse {
  const b = body as { account_id?: unknown; config?: unknown } | null | undefined;
  return b?.account_id === accountId && typeof b.config === "object" && b.config !== null;
}

export function bundleSplitInboxes(answer: unknown): SplitInboxResponse[] {
  const answers = (answer as { answers?: unknown } | null | undefined)?.answers;
  return (Array.isArray(answers) ? answers : []).flatMap((a) => {
    const ans = a as { accountId?: unknown; read?: unknown; body?: unknown; status?: unknown };
    return typeof ans.accountId === "string" && ans.read === "splitInbox" && ans.status == null && isSplitInbox(ans.body, ans.accountId)
      ? [ans.body] : [];
  });
}

export const bundleSplitInbox = (answer: unknown, accountId: string): SplitInboxResponse | undefined =>
  bundleSplitInboxes(answer).find((s) => s.account_id === accountId);

export function seedSplitInbox(qc: QueryClient, accountId: string, body: SplitInboxResponse): void {
  if (qc.getQueryData(splitInboxKey(accountId)) === undefined) qc.setQueryData(splitInboxKey(accountId), body);
}

export interface SplitInboxEdits {
  account_ids: string[];
  group_count?: number;
  chatter_groups?: Record<string, number | null>;
  assignments?: Record<string, number | null>;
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

export interface InboxModel {
  accountId: string;
  groupCount: number | null;
  pick: number | null;
  locked: boolean;
  failed: boolean;
}

export interface InboxScope {
  groupCount: number;
  locked: boolean;
  group: number | null;
  custom: boolean;
  models: readonly InboxModel[];
  of: ((accountId: string, fanId: FanId) => boolean) | null;
  allLoaded: boolean;
  pending: ReadonlySet<string>;
  failed: ReadonlySet<string>;
  invalid: Readonly<Record<string, number>>;
  pickKey: string;
}

const acceptsPick = (groupCount: number | null, group: number) =>
  groupCount == null || (groupCount > 1 && group <= groupCount);

export function pickEveryModel(models: readonly InboxModel[], group: number | null): Record<string, number | null> {
  return Object.fromEntries(models.flatMap((m) => m.locked ? [] : [[
    m.accountId, group != null && acceptsPick(m.groupCount, group) ? group : null,
  ]]));
}

export function effectiveInboxScope(
  splits: ReadonlyMap<string, SplitRead>, stored: Readonly<Record<string, number>>,
): InboxScope {
  const invalid: Record<string, number> = {};
  const models = [...splits].map(([accountId, s]): InboxModel => {
    const config = s.status === "success" ? s.config : null;
    const lock = lockedGroup(config, s.myGroup);
    const saved = Object.hasOwn(stored, accountId) ? stored[accountId] : null;
    const stale = config != null && saved != null && !acceptsPick(config.group_count, saved);
    if (stale) invalid[accountId] = saved;
    return {
      accountId, groupCount: config?.group_count ?? null, pick: lock ?? (stale ? null : saved), locked: lock != null,
      failed: s.status === "error",
    };
  });
  const split = models.filter((m) => m.groupCount == null || m.groupCount > 1);
  const picks = Object.fromEntries(split.flatMap((m) => (m.pick == null ? [] : [[m.accountId, m.pick]])));
  const gate = inboxGate(picks, splits);
  const of = Object.keys(picks).length === 0
    ? null
    : (aid: string, fanId: FanId) => splits.has(aid) && gate.of(aid, fanId) === "in";
  const shown = new Set(split.map((m) => m.pick));
  const loaded = models.flatMap((m) => (m.groupCount == null ? [] : [m.groupCount]));
  const free = split.some((m) => !m.locked) ? split.filter((m) => !m.locked) : split;
  const splitCounts = free.flatMap((m) => (m.groupCount == null || m.groupCount <= 1 ? [] : [m.groupCount]));
  return {
    groupCount: splitCounts.length === 0 ? 1 : Math.min(...splitCounts),
    locked: split.length > 0 && split.every((m) => m.locked),
    group: shown.size === 1 ? [...shown][0] : null,
    custom: shown.size > 1,
    models,
    of,
    allLoaded: loaded.length === splits.size,
    pending: gate.pending,
    failed: gate.failed,
    invalid,
    pickKey: models.map((m) => `${m.accountId}:${m.pick ?? ""}`).join(","),
  };
}
