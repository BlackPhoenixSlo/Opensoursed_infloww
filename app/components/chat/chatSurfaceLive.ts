import { focusManager, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";

import { MASS_PLACEHOLDER_MIN } from "@/hooks/useChatMessages";
import { freshestFirst } from "@/hooks/useFanSpend";
import { chatDetailQuery } from "@/lib/chatDetailQuery";
import { sameUserId, type FanId } from "@/lib/fanId";
import { parseUtc } from "@/lib/format";
import type { OFChatItem, OFMessage } from "@/lib/relay";

import { resolveSide } from "./messageListParts";

// OF lastReadMessageId only grows, so the larger copy is fresher.
export function newestReadPointer(a?: number | null, b?: number | null): number | null {
  if (a == null) return b ?? null;
  if (b == null) return a;
  return Math.max(a, b);
}

type Page = { rows: OFChatItem[]; hasMore: boolean; askedSeq?: number; askedAt?: number };
type Infinite = { pages: Page[]; pageParams: unknown[] };

export function chatsKeyCoversAccount(key: readonly unknown[], accountId: string): boolean {
  if (!Array.isArray(key) || key[0] !== "chats") return false;
  if ((key[1] === "model" || key[1] === "all") && typeof key[2] === "string" && key[2]) {
    return key[2].split(",").includes(accountId);
  }
  return true;
}

export function chatsKeyCoversAnyAccount(key: readonly unknown[], accounts: ReadonlySet<string>): boolean {
  if (!Array.isArray(key) || key[0] !== "chats") return false;
  if ((key[1] === "model" || key[1] === "all") && typeof key[2] === "string" && key[2]) {
    for (const token of key[2].split(",")) {
      if (accounts.has(token)) return true;
    }
    return false;
  }
  return true;
}

export function findLiveChat(
  qc: QueryClient,
  accountId: string,
  fanId: FanId,
): OFChatItem | null {
  let best: OFChatItem | null = null;
  let bestSeq = -Infinity;
  let bestAt = -Infinity;
  for (const q of freshestFirst(qc, ["chats"])) {
    if (!chatsKeyCoversAccount(q.queryKey, accountId)) continue;
    const data = q.state.data as Infinite | undefined;
    if (!data?.pages) continue;
    const qAt = q.state.dataUpdatedAt;
    for (const p of data.pages) {
      for (const c of p.rows) {
        if ((c.__accountId ?? "") !== accountId || !sameUserId(c.withUser.id, fanId)) continue;
        const seq = p.askedSeq ?? -Infinity;
        const at = p.askedAt ?? qAt;
        const better = best === null
          || (seq !== -Infinity && bestSeq !== -Infinity ? seq > bestSeq : at > bestAt);
        if (better) {
          best = c;
          bestSeq = seq;
          bestAt = at;
        }
        break;
      }
    }
  }
  return best;
}

export function sameChatSurfaceRow(
  a: OFChatItem | null,
  b: OFChatItem | null,
  needPreview: boolean,
): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  if ((a.__accountId ?? "") !== (b.__accountId ?? "")) return false;
  if (!sameUserId(a.withUser.id, b.withUser.id)) return false;
  if (a.lastReadMessageId !== b.lastReadMessageId) return false;
  if (a.countPinnedMessages !== b.countPinnedMessages) return false;
  if (a.canSendMessage !== b.canSendMessage) return false;
  if (a.canNotSendReason !== b.canNotSendReason) return false;
  if (a.withUser.username !== b.withUser.username) return false;
  if (a.withUser.name !== b.withUser.name) return false;
  if (a.withUser.displayName !== b.withUser.displayName) return false;
  if (a.withUser.customNickname !== b.withUser.customNickname) return false;
  if (a.withUser.notice !== b.withUser.notice) return false;
  if (needPreview) {
    if (a.lastMessage?.id !== b.lastMessage?.id) return false;
    if (a.lastMessage?.text !== b.lastMessage?.text) return false;
    if (a.lastMessage?.createdAt !== b.lastMessage?.createdAt) return false;
    if (a.lastMessage?._tempId !== b.lastMessage?._tempId) return false;
    const aFrom = a.lastMessage?.fromUser?.id;
    const bFrom = b.lastMessage?.fromUser?.id;
    if ((aFrom != null || bFrom != null) && !sameUserId(aFrom, bFrom)) return false;
    if (a.lastMessage?.mediaCount !== b.lastMessage?.mediaCount) return false;
    if (a.lastMessage?.price !== b.lastMessage?.price) return false;
    if (Boolean(a.lastMessage?.isTip) !== Boolean(b.lastMessage?.isTip)) return false;
    if (a.lastMessage?.isFree !== b.lastMessage?.isFree) return false;
  }
  return true;
}

const SEEN_POLL_STOP_MS = 30 * 60_000;
const SEEN_POLL_STEPS: readonly (readonly [untilMs: number, everyMs: number])[] = [
  [6 * 60_000, 30_000],
  [10 * 60_000, 60_000],
  [20 * 60_000, 120_000],
  [SEEN_POLL_STOP_MS, 300_000],
];

export function seenPollDelay(s: {
  visible: boolean;
  outgoingId: number | null;
  readPointer: number | null;
  ageMs: number;
}): number | null {
  if (!s.visible || s.outgoingId == null) return null;
  if (s.readPointer != null && s.readPointer >= s.outgoingId) return null;
  const step = SEEN_POLL_STEPS.find(([untilMs]) => s.ageMs < untilMs);
  return step && s.ageMs + step[1] <= SEEN_POLL_STOP_MS ? step[1] : null;
}

export type OutgoingRef = { id: number; at: number };

export function newestOutgoing(messages: readonly OFMessage[], ownerUserId: FanId | null): OutgoingRef | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (resolveSide(m, ownerUserId) !== "right") continue;
    const id = typeof m.id === "number" ? m.id : Number(m.id);
    if (!Number.isFinite(id) || id <= 0 || id >= MASS_PLACEHOLDER_MIN) continue;
    const at = parseUtc(m.createdAt)?.getTime();
    return at == null ? null : { id, at };
  }
  return null;
}

const subscribeFocus = (cb: () => void) => focusManager.subscribe(cb);
const isFocused = () => focusManager.isFocused();

function readPointerOf(row: OFChatItem | undefined): number | null {
  const id = Number(row?.lastReadMessageId);
  return Number.isFinite(id) && id > 0 ? id : null;
}

export function useSeenPointerPoll(
  accountId: string | null,
  fanId: FanId | null,
  outgoing: OutgoingRef | null,
  readPointer: number | null,
  enabled = true,
): number | null {
  const qc = useQueryClient();
  const visible = useSyncExternalStore(subscribeFocus, isFocused, () => true);
  const on = enabled && !!accountId && fanId != null && outgoing != null
    && seenPollDelay({ visible: true, outgoingId: outgoing.id, readPointer, ageMs: Date.now() - outgoing.at }) != null;
  const { data } = useQuery({
    ...chatDetailQuery(accountId ?? "", fanId ?? ""),
    enabled: on,
    // eslint-disable-next-line local/no-fixed-polling -- no fan-read event exists; age-timed, stops once Seen or at 30 min
    refetchInterval: (q) => (on && outgoing ? seenPollDelay({
      visible,
      outgoingId: outgoing.id,
      readPointer: newestReadPointer(readPointer, readPointerOf(q.state.data)),
      ageMs: Date.now() - outgoing.at,
    }) : null) ?? false,
  });

  useEffect(() => {
    if (on && !visible) void qc.cancelQueries({ queryKey: chatDetailQuery(accountId ?? "", fanId ?? "").queryKey, exact: true });
  }, [on, visible, qc, accountId, fanId]);

  return newestReadPointer(readPointer, enabled ? readPointerOf(data) : null);
}
