"use client";


import { useEffect, useMemo, useRef } from "react";
import { useQuery, useQueryClient, type Query, type QueryClient } from "@tanstack/react-query";

import { liveHeadFetched, MASS_PLACEHOLDER_END, MASS_PLACEHOLDER_MIN, orderThread, selectMessages } from "@/hooks/useChatMessages";
import { patchQueryData } from "@/lib/cacheWrite";
import { dropTombstoned } from "@/lib/threadCache";
import { toUtcIso } from "@/hooks/useInboxRealtime";
import { relay, type OFChatItem, type OFMessage } from "@/lib/relay";
import { isValidFanId, type FanId } from "@/lib/fanId";
import { SEED_PAGE } from "@/lib/screenBundle";

// Mirrors the relay's cutoff so a stale mass placeholder is not re-seeded on reload.
const SEED_PLACEHOLDER_MAX_AGE_MS = 60 * 60_000;

interface LocalMessageRow {
  account_id: string;
  fan_id: FanId;
  message_id: FanId;
  direction: "in" | "out";
  sender_name: string | null;
  body: string | null;
  media_count: number | null;
  price_cents: number | null;
  is_tip: boolean | null;
  is_paid: boolean | null;
  is_unsent: boolean | null;
  purchased_at: string | null;
  created_at: string | null;
}

type HeadRow = Pick<LocalMessageRow,
  "message_id" | "direction" | "sender_name" | "body" | "media_count" | "price_cents" | "is_tip" | "is_paid" | "created_at">;

type SeedRow = HeadRow & Partial<LocalMessageRow>;

interface LocalMessagesResp {
  messages: SeedRow[];
  limit: number;
  next_before_id: FanId | null;
  partial?: true;
}

export interface ThreadHead {
  fan_id: FanId;
  messages: HeadRow[];
}

// Own key, never ["messages", ...]: two useQuerys on one key race their queryFns and can skip the OF fetch; ChatSurface copies rows across once.
export const seedKey = (accountId: string | null, fanId: FanId | null) =>
  ["messages-local-seed", accountId, fanId] as const;

export function dropSeedMessage(
  qc: QueryClient,
  accountId: string | null,
  fanId: FanId | null,
  messageId: number | string,
): void {
  qc.setQueriesData<LocalMessagesResp>(
    { queryKey: seedKey(accountId, fanId) },
    (curr) => (curr
      // Compared as text: a Fansly message id is a snowflake past 2^53.
      ? { ...curr, messages: curr.messages.filter((r) => String(r.message_id) !== String(messageId)) }
      : curr),
  );
}

// fresh: the chat has a message newer than any seed cached so far.
export function seedQueryOptions(accountId: string | null, fanId: FanId | null, limit = SEED_PAGE, fresh = false) {
  return {
    queryKey: [...seedKey(accountId, fanId), limit] as const,
    queryFn: () => {
      const qs = new URLSearchParams({ limit: String(limit) });
      return relay.get<LocalMessagesResp>(
        `/admin/messages/${encodeURIComponent(accountId as string)}/${fanId}?${qs.toString()}`,
      );
    },
    staleTime: fresh ? 0 : (q: Query<LocalMessagesResp>) => (q.state.data?.partial ? 0 : 5 * 60 * 1000),
    gcTime: 30 * 60 * 1000,
  };
}

const newestAt = (rows: readonly SeedRow[]) => Date.parse(toUtcIso(rows[0]?.created_at ?? undefined));

export function headReplacesSeed(prev: LocalMessagesResp | undefined, head: readonly HeadRow[]): boolean {
  if (head.length === 0) return false;
  if (!prev) return true;
  if (!prev.partial) return false;
  const was = newestAt(prev.messages);
  return !Number.isFinite(was) || newestAt(head) > was;
}

export function seedThreadHeads(
  qc: QueryClient,
  accountId: string,
  rows: readonly OFChatItem[],
  heads: readonly ThreadHead[] | undefined,
): void {
  if (!heads?.length) return;
  const fans = new Map(rows.map((r) => [String(r.withUser?.id), r.withUser?.id]));
  for (const h of heads) {
    const fanId = fans.get(String(h.fan_id));
    if (fanId == null || !Array.isArray(h.messages)) continue;
    if (qc.getQueryData<OFMessage[]>(["messages", accountId, fanId])?.length) continue;
    const { queryKey } = seedQueryOptions(accountId, fanId);
    if (!headReplacesSeed(qc.getQueryData<LocalMessagesResp>(queryKey), h.messages)) continue;
    qc.setQueryData<LocalMessagesResp>(queryKey, {
      messages: h.messages, limit: h.messages.length, next_before_id: null, partial: true,
    });
  }
}

export function partialSeedFits(rows: readonly OFMessage[], lastId: FanId | null | undefined): boolean {
  return lastId == null || rows.some((m) => String(m.id) === String(lastId));
}

const EMPTY_MESSAGES: OFMessage[] = [];

function seedApplies(
  rows: readonly OFMessage[],
  partial: boolean,
  accountId: string | null,
  fanId: FanId | null,
  chatLastId: FanId | null | undefined,
): accountId is string {
  if (!accountId || fanId == null || rows.length === 0) return false;
  return !partial || (!liveHeadFetched(accountId, fanId) && partialSeedFits(rows, chatLastId));
}

export function mergePendingSeed(
  data: OFMessage[] | undefined,
  seedRows: OFMessage[],
  partial: boolean,
  accountId: string | null,
  fanId: FanId | null,
  chatLastId: FanId | null | undefined,
): OFMessage[] {
  if (data !== undefined) return data;
  if (!seedApplies(seedRows, partial, accountId, fanId, chatLastId)) return EMPTY_MESSAGES;
  return dropTombstoned(accountId, selectMessages(mergeSeedIntoMessages(undefined, seedRows)));
}

// Once per open; the merge only adds missing rows so the OF fetch / realtime patcher stay authoritative (not `initialData`: it fights the patcher).
export function useSeedIntoThread(
  seed: { rows: OFMessage[]; partial: boolean },
  accountId: string | null,
  fanId: FanId | null,
  chatLastId: FanId | null | undefined,
): void {
  const qc = useQueryClient();
  const hydratedRef = useRef<"partial" | "full" | null>(null);
  useEffect(() => {
    if (hydratedRef.current === "full") return;
    const stage = seed.partial ? "partial" : "full";
    if (hydratedRef.current === stage) return;
    if (!seedApplies(seed.rows, seed.partial, accountId, fanId, chatLastId)) return;
    hydratedRef.current = stage;
    patchQueryData<OFMessage[]>(
      qc, ["messages", accountId, fanId],
      (prev) => mergeSeedIntoMessages(prev, seed.rows),
    );
  }, [seed.rows, seed.partial, chatLastId, accountId, fanId, qc]);
}

export function useChatMessagesLocal(opts: {
  enabled?: boolean;
  accountId: string | null;
  fanId: FanId | null;
  limit?: number;
}): { rows: OFMessage[]; isLoading: boolean; partial: boolean } {
  const { enabled = true, accountId, fanId, limit = SEED_PAGE } = opts;
  const q = useQuery<LocalMessagesResp>({
    ...seedQueryOptions(accountId, fanId, limit),
    enabled: enabled && !!accountId && fanId != null,
    refetchOnWindowFocus: false,
    refetchOnMount: (query) => !!query.state.data?.partial,
  });

  const rows: OFMessage[] = useMemo(() => {
    const mapped = mapRows(q.data?.messages ?? [], accountId, fanId);
    return q.data?.partial ? mapped.map((m) => ({ ...m, _head: true as const })) : mapped;
  }, [q.data, accountId, fanId]);

  return { rows, isLoading: q.isLoading, partial: !!q.data?.partial };
}

// beforeId must be an id OF handed us: synthetic ids (mass 5e15, tips 6e15) sit above real ones and would be re-admitted.
export async function fetchOlderSeed(
  accountId: string | null,
  fanId: FanId | null,
  beforeId: FanId | null,
  limit = 30,
): Promise<OFMessage[]> {
  if (!accountId || fanId == null || !isValidFanId(beforeId)) return [];
  try {
    const qs = new URLSearchParams({ limit: String(limit), before_id: String(beforeId) });
    const resp = await relay.get<LocalMessagesResp>(
      `/admin/messages/${encodeURIComponent(accountId)}/${fanId}?${qs.toString()}`,
    );
    return mapRows(resp.messages ?? [], accountId, fanId);
  } catch {
    return [];
  }
}

export function mergeSeedIntoMessages(
  prev: OFMessage[] | undefined,
  seed: OFMessage[],
): OFMessage[] {
  // Via orderThread, not a prepend: ledger-tip ids (6e15 band) say nothing about time and would stack at the top.
  if (!prev || prev.length === 0) return orderThread(seed);
  const have = new Set(prev.map((m) => String(m.id)));
  const missing = seed.filter((m) => !have.has(String(m.id)));
  return orderThread(missing.length > 0 ? [...missing, ...prev] : prev);
}

export function savedRowsOnly(rows: readonly OFMessage[], seedIds: ReadonlySet<string>): boolean {
  return rows.every((m) => m._head || seedIds.has(String(m.id)) || (m._tempId ?? 0) < 0);
}

export function hasRealHistory(
  rows: readonly OFMessage[],
  cachedAtOpen: ReadonlySet<string>,
  seed: readonly OFMessage[] | null,
): boolean {
  const seedIds = new Set((seed ?? []).map((m) => String(m.id)));
  return rows.some((m) => {
    if (m._isFutureScheduled || (m._tempId ?? 0) < 0 || (typeof m.id === "number" && m.id >= MASS_PLACEHOLDER_MIN)) return false;
    const id = String(m.id);
    return !seedIds.has(id) && (seed != null || !cachedAtOpen.has(id));
  });
}

export function mapRows(
  raw: readonly SeedRow[],
  accountId: string | null,
  fanId: FanId | null,
  now: number = Date.now(),
): OFMessage[] {
  if (raw.length === 0 || !accountId || fanId == null) return [];
  const ascending = raw.slice().reverse();
  const ownerId: FanId = accountId;
  const out: OFMessage[] = [];
  for (const r of ascending) {
    if (!isValidFanId(r.message_id)) continue;
    if (r.is_unsent) continue;
    // Band-scoped: ids >= MASS_PLACEHOLDER_END are permanent ledger TIP rows; never age them out.
    if (typeof r.message_id === "number" && r.message_id >= MASS_PLACEHOLDER_MIN && r.message_id < MASS_PLACEHOLDER_END) {
      const at = Date.parse(toUtcIso(r.created_at ?? undefined));
      if (!Number.isFinite(at) || now - at > SEED_PLACEHOLDER_MAX_AGE_MS) continue;
    }
    const isOut = r.direction === "out";
    const row: OFMessage & { _side: "left" | "right" } = {
      id: r.message_id,
      text: r.body ?? "",
      fromUser: {
        id: isOut ? ownerId : fanId,
        name: r.sender_name ?? "",
      },
      // The relay's created_at is naive UTC; raw, a non-UTC browser reads it as local time.
      createdAt: r.created_at ? toUtcIso(r.created_at) : new Date().toISOString(),
      media: [],
      mediaCount: r.media_count ?? 0,
      price: (r.price_cents ?? 0) / 100,
      isTip: !!r.is_tip,
      isPaid: !!r.is_paid,
      _side: isOut ? "right" : "left",
    };
    out.push(row);
  }
  return out;
}
