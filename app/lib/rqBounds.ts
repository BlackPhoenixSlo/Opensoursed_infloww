import type { Query, QueryClient } from "@tanstack/react-query";

import { forgetThreadHead, liveHeadFetched } from "@/hooks/useChatMessages";
import { shouldPersistKey } from "@/lib/persistPolicy";
import type { OFMessage } from "@/lib/relay";
import { sendStash } from "@/lib/sendStash";

export const DEFAULT_INACTIVE_CAP = 24;

const SEED_FAMILY = "messages-local-seed";
const OPENED_SEED_FAMILY = `${SEED_FAMILY}:opened`;
export const OPENED_SEEDS_CAP = 24;
const openedSeeds = new WeakSet<Query>();

export const INACTIVE_FAMILY_CAPS: Readonly<Record<string, number>> = {
  chats: 48,
  messages: 100,
  [SEED_FAMILY]: 240,
  [OPENED_SEED_FAMILY]: OPENED_SEEDS_CAP,
  "of-user": 100,
  "fan-chat-media": 50,
  "chat-pinned": 50,
  "fan-insights": 50,
  "fan-ppv-history": 50,
  "mass-exclude": 50,
  "scheduled-sends": 50,
  "vault-history": 50,
  "fan-spend": 24,
  fan: 24,
  "money-rail-attrib": 12,
  "chat-detail": 12,
  "msg-attribution": 4,
  "translate-out": 4,
};

const PROTECTED_HEADS = new Set(["of-mirror-data", "shifts"]);

export type QueryUsedAt = (q: Query) => number;

function familyOf(queryKey: readonly unknown[]): string {
  const head = queryKey[0];
  return typeof head === "string" && head ? head : "_other";
}

function noteSeedUse(type: string, q: Query): void {
  if (q.queryKey[0] !== SEED_FAMILY) return;
  if (type === "observerRemoved" && q.state.data) openedSeeds.add(q);
  else if (type === "updated" && q.getObserversCount() === 0) openedSeeds.delete(q);
}

function capFamilyOf(q: Query): string {
  const [head, accountId, fanId] = q.queryKey;
  const inThread = head === SEED_FAMILY && openedSeeds.has(q)
    && typeof accountId === "string" && (typeof fanId === "string" || typeof fanId === "number") && liveHeadFetched(accountId, fanId);
  return inThread ? OPENED_SEED_FAMILY : familyOf(q.queryKey);
}

function hasUnresolvedSend(q: Query): boolean {
  if (q.queryKey[0] !== "messages" || !Array.isArray(q.state.data)) return false;
  for (const m of q.state.data as OFMessage[]) {
    if (!m || typeof m !== "object") continue;
    if (m._pending || m._failed || (typeof m._tempId === "number" && sendStash.get(m._tempId) !== undefined)) {
      return true;
    }
  }
  return false;
}

function isProtected(q: Query): boolean {
  if (q.getObserversCount() > 0 || q.state.fetchStatus !== "idle") return true;
  if (!(familyOf(q.queryKey) in INACTIVE_FAMILY_CAPS) && shouldPersistKey(q.queryKey)) return true;
  const head = q.queryKey[0];
  return typeof head === "string" && PROTECTED_HEADS.has(head);
}

function maybeForgetHead(q: Query): void {
  if (q.queryKey[0] !== "messages" || typeof q.queryKey[1] !== "string") return;
  const fanId = q.queryKey[2];
  if (typeof fanId === "string" || typeof fanId === "number") forgetThreadHead(q.queryKey[1], fanId);
}

export function pickInactiveEvictions(
  queries: readonly Query[],
  usedAt: QueryUsedAt,
  caps: Readonly<Record<string, number>> = INACTIVE_FAMILY_CAPS,
  defaultCap: number = DEFAULT_INACTIVE_CAP,
): Query[] {
  const byFamily = new Map<string, Query[]>();
  for (const q of queries) {
    if (isProtected(q)) continue;
    const fam = capFamilyOf(q);
    let list = byFamily.get(fam);
    if (!list) {
      list = [];
      byFamily.set(fam, list);
    }
    list.push(q);
  }
  const evict: Query[] = [];
  for (const [fam, list] of byFamily) {
    const cap = caps[fam] ?? defaultCap;
    if (list.length <= cap) continue;
    const eligible = fam === "messages" ? list.filter((q) => !hasUnresolvedSend(q)) : list;
    if (eligible.length <= cap) continue;
    eligible.sort((a, b) => usedAt(a) - usedAt(b));
    const drop = eligible.length - cap;
    for (let i = 0; i < drop; i++) evict.push(eligible[i]);
  }
  return evict;
}

export function trimInactiveQueries(
  qc: QueryClient,
  usedAt: QueryUsedAt = (q) => q.state.dataUpdatedAt,
): number {
  const cache = qc.getQueryCache();
  const victims = pickInactiveEvictions(cache.getAll(), usedAt);
  for (const q of victims) {
    cache.remove(q);
    maybeForgetHead(q);
  }
  return victims.length;
}

export function attachRqBounds(
  qc: QueryClient,
  usedAt: QueryUsedAt = (q) => q.state.dataUpdatedAt,
): () => void {
  const cache = qc.getQueryCache();
  let queued = false;
  let trimming = false;
  let disposed = false;

  const sweep = () => {
    queued = false;
    if (disposed || trimming) return;
    trimming = true;
    try {
      trimInactiveQueries(qc, usedAt);
    } finally {
      trimming = false;
    }
  };

  const unsub = cache.subscribe((event) => {
    if (event.type === "removed") {
      maybeForgetHead(event.query);
      return;
    }
    noteSeedUse(event.type, event.query);
    if (trimming || queued) return;
    if (event.type !== "observerRemoved" && event.type !== "added" && event.type !== "updated") return;
    queued = true;
    queueMicrotask(sweep);
  });

  return () => {
    disposed = true;
    unsub();
  };
}
