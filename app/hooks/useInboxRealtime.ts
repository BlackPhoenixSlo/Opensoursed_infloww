"use client";


import { accountPlatform, platformRow } from "@/lib/platformTable";

import { useEffect, useMemo, useRef } from "react";
import { hashKey, notifyManager, useQueryClient, type Query, type QueryClient } from "@tanstack/react-query";

import { invalidateFanvueChat } from "@/components/fanvue-manager/chatRead";
import { vaultHistoryKey } from "@/hooks/useFanVaultHistory";
import { isMsgAttributionKey } from "@/hooks/useChatAttribution";
import { refreshFanSent } from "@/lib/savedRepliesKeys";
import { eventBus, type EventEnvelope } from "@/lib/events";
import { useRosterCountActions } from "@/hooks/useRosterCounts";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { notifyWarmer } from "@/hooks/notifyWarmer";
import { prefetchChatMessages } from "@/hooks/useChatMessages";
import { ofUserFullKey } from "@/hooks/useOFUser";
import { useRosterRef } from "@/hooks/useAccountRow";
import { fanNameBatcher } from "@/hooks/fanNames";
import { patchQueryData } from "@/lib/cacheWrite";
import { scheduledSendsKey } from "@/hooks/useServerScheduledSends";
import type { OFChatItem, OFMessage } from "@/lib/relay";
import { compareFanIds, isValidFanId, sameUserId, type FanId } from "@/lib/fanId";
import {
  applyReply, bumpChatPages, fanRowMatcher, keyHoldsAccount, freshestFanRow, decodeChatsKey, viewAdmits, parseReadFlip, parseReply, patchChatCaches, pendingChatPages, rowNewerThan,
  type ChatPages,
  type Reply,
} from "@/lib/chatsCache";
import { evictMessage, insertByCreatedAt, insertMsg, insertOutboundEcho, previewAfterDelete, tombstoneMessage, toUtcIso } from "@/lib/threadCache";
import { perfLog, perfOpId } from "@/lib/perfLog";
import { arrivalOf, dmMeta, dmSettle, dmWatch, recvNow, type Arrival, type DmOutcome } from "@/lib/streamExcess";
import { afterPaint } from "@/hooks/useVisibleWait";

export const RELIST_MS = 2_000;
export const TX_COALESCE_MS = 500;

interface ChatMessagePayload {
  id: number;
  text?: string;
  fromUser?: { id: FanId; name?: string; username?: string; avatar?: string; displayName?: string | null };
  toUser?: { id: FanId };
  chatUserId?: FanId;
  isFromQueue?: boolean;
  createdAt?: string;
  mediaCount?: number;
  media?: OFMessage["media"];
  price?: number | string;
  giphyId?: string | null;
  replyToMessageId?: OFMessage["replyToMessageId"];
  replyToMessage?: OFMessage["replyToMessage"];
  isFree?: boolean;
  isTip?: boolean;
  tipAmount?: number;
  currency?: string | null;
  isOpened?: boolean;
}

export interface ChatMessageEvent {
  api2_chat_message?: ChatMessagePayload;
  __account_id?: string;
  __fan_id?: FanId;
}

export interface ChatTarget {
  accountId: string;
  fanId: FanId;
  isOutbound: boolean;
  msg: ChatMessagePayload;
  fromId: FanId;
}

function creatorIdOf(accountId: string): FanId {
  const n = Number(accountId);
  return Number.isSafeInteger(n) && String(n) === accountId ? n : accountId;
}

export function resolveChatTarget(e: ChatMessageEvent): ChatTarget | null {
  const accountId = e.__account_id ?? null;
  const msg = e.api2_chat_message ?? null;
  if (!accountId || !msg) return null;
  if (!msg.fromUser) {
    const fanId = msg.chatUserId;
    if (msg.isFromQueue || !isValidFanId(fanId)) return null;
    const fromId = creatorIdOf(accountId);
    return { accountId, fanId, isOutbound: true, msg: { ...msg, fromUser: { id: fromId } }, fromId };
  }
  const fromId = msg.fromUser.id;
  const isOutbound = sameUserId(fromId, accountId);
  if (!isOutbound && !isValidFanId(fromId)) return null;
  const fanId = isOutbound ? (e.__fan_id ?? msg.toUser?.id ?? null) : fromId;
  if (!isValidFanId(fanId)) return null;
  return { accountId, fanId, isOutbound, msg, fromId };
}

export function findFanChatRow(
  qc: QueryClient,
  accountId: string,
  fanId: FanId,
): OFChatItem | null {
  const caches = qc.getQueryCache().findAll({ queryKey: ["chats"] })
    .map((q) => pendingChatPages(qc, q.queryHash) ?? (q.state.data as ChatPages | undefined));
  return freshestFanRow(caches, accountId, fanId);
}

// Prefix-matched so trailing key parts are covered; pinned/popout drawers never remount, so only an active refetch updates them.
function invalidateFanSpecificRevenue(qc: QueryClient, accountId: string, fanId: FanId) {
  void qc.invalidateQueries({ queryKey: ["fan-ppv-history", accountId, fanId] });
  void qc.invalidateQueries({ queryKey: ["fan-insights", accountId, fanId] });
  void qc.invalidateQueries({ queryKey: ["fan-chat-media", accountId, fanId] });
  void qc.invalidateQueries({ queryKey: ofUserFullKey(accountId, fanId), exact: true });
  void qc.invalidateQueries({ queryKey: ["fan", accountId, fanId] });
  void qc.invalidateQueries({ queryKey: vaultHistoryKey(accountId, fanId) });
  void refreshFanSent(qc, accountId, fanId);
}

function invalidateAccountSpendRevenue(
  qc: QueryClient,
  accountId: string,
  fanIds: ReadonlySet<string>,
  refetchType: "active" | "none" = "active",
) {
  const purchases = ["last-purchases", accountId];
  void qc.invalidateQueries({ queryKey: purchases, refetchType });
  const queryKey = ["fan-spend", accountId];
  const holdsFan = (q: Query) => String(q.queryKey[2] ?? "").split(",").some((id) => fanIds.has(id));
  void qc.invalidateQueries({ queryKey, predicate: holdsFan, refetchType });
  // TanStack keeps a first read running through an invalidate, so the pre-sale amount would land as fresh.
  const firstReads = new Set([{ queryKey: purchases }, { queryKey, predicate: holdsFan }]
    .flatMap((f) => qc.getQueryCache().findAll({ ...f, fetchStatus: "fetching" }))
    .filter((q) => q.state.data === undefined));
  if (firstReads.size) void qc.resetQueries({ predicate: (q) => firstReads.has(q) });
}

type DmKind = "dm.row" | "dm.bubble";
type DmProbe = readonly [kind: DmKind, selector: string];
interface DmPending { cancel: () => void; settle: (hidden: boolean) => void }

const attrIs = (attr: string, value: string) => `[${attr}="${value.replace(/["\\]/g, "\\$&")}"]`;
const rendered = (selector: string) => document.querySelector(selector) !== null;

function dmTracker() {
  const pending = new Set<DmPending>();
  const log = (accountId: string, a: Arrival, kind: DmKind, outcome: DmOutcome) => {
    const meta = dmMeta(accountId, outcome, a.excessMs, recvNow() - a.at);
    if (kind === "dm.row") perfLog(perfOpId("dm.row"), "dm.row", "done", meta, a.at);
    else perfLog(perfOpId("dm.bubble"), "dm.bubble", "done", meta, a.at);
  };
  const track = (accountId: string, a: Arrival, p: Parameters<typeof dmWatch>[0], probes: readonly DmProbe[]) => {
    const watch = dmWatch(p);
    const watched = probes.filter(([kind]) => (kind === "dm.row" ? watch.row : watch.bubble));
    if (!watched.length) return;
    const span: DmPending = {
      cancel: () => {},
      settle: (hidden) => {
        pending.delete(span);
        for (const [kind, selector] of watched) {
          log(accountId, a, kind, dmSettle({ hidden, rendered: !hidden && rendered(selector) }));
        }
      },
    };
    pending.add(span);
    span.cancel = afterPaint(() => span.settle(false));
  };
  const flush = () => {
    for (const span of [...pending]) { span.cancel(); span.settle(true); }
  };
  const onVis = () => { if (document.hidden) flush(); };
  document.addEventListener("visibilitychange", onVis);
  return { track, stop: () => { document.removeEventListener("visibilitychange", onVis); flush(); } };
}

export function applyCachedReply(qc: QueryClient, accountId: string, reply: Reply): void {
  patchChatCaches(qc, accountId, (data, { key }) => applyReply(key, data, accountId, reply));
}

export { insertByCreatedAt, toUtcIso };

function relistSoon(flush: (accountIds: ReadonlySet<string>) => void) {
  let due = new Set<string>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  return {
    call: (accountId: string) => {
      due.add(accountId);
      clearTimeout(timer);
      timer = setTimeout(() => {
        const ids = due;
        due = new Set();
        flush(ids);
      }, RELIST_MS);
    },
    cancel: () => clearTimeout(timer),
  };
}

export function useInboxRealtime() {
  const qc = useQueryClient();
  const roster = useRosterRef();

  const accounts = useActiveAccounts();
  const { refreshOne } = useRosterCountActions();
  const allowedAccountIds = useMemo(
    () => new Map(accounts.map((a) => [String(a.id), platformRow(accountPlatform(a))])),
    [accounts],
  );
  const allowedRef = useRef(allowedAccountIds);
  allowedRef.current = allowedAccountIds;
  const accountsRef = useRef(accounts);
  accountsRef.current = accounts;

  useEffect(() => {
    const badgeTimers = new Map<string, ReturnType<typeof setTimeout>>();
    // A mass unsend fires one delete per fan: coalesce into one list refetch so rows get OF's real last message.
    const refetchLists = relistSoon((ids) => void qc.invalidateQueries({
      queryKey: ["chats"],
      predicate: (q) => [...ids].some((a) => keyHoldsAccount(decodeChatsKey(q.queryKey), a)),
    }));
    const rereadHeads = relistSoon((ids) => {
      const models = accountsRef.current.filter((a) => ids.has(a.id));
      void import("@/hooks/useChatList").then((m) => Promise.all([
        m.spliceCellHeads(qc, roster, ids, null),
        ...models.map((a) => m.refreshChatHead(qc, roster, { kind: "model", accountId: a.id }, [a])),
      ])).catch(() => {});
    });
    const offRead = eventBus.on("chat_read_changed", (env: EventEnvelope) => {
      const accountId = env.__account_id;
      const flip = parseReadFlip(env.chat_read_changed);
      if (!accountId || !flip || !allowedRef.current.get(accountId)?.managerPath) return;
      invalidateFanvueChat(qc, accountId, flip.fanId, "inactive");
      clearTimeout(badgeTimers.get(accountId));
      badgeTimers.set(accountId, setTimeout(() => {
        badgeTimers.delete(accountId);
        void refreshOne(accountId, { fallbackToAll: false, queue: true });
      }, 250));
    });
    const names = fanNameBatcher(qc, roster, (aid) => allowedRef.current.has(aid));
    const dm = dmTracker();
    const warmNotified = notifyWarmer(qc);
    const pendingThreads = new Map<string, { key: readonly unknown[]; data: OFMessage[] }>();
    const pendingSeeds = new Map<string, { key: readonly unknown[]; data: { list: OFChatItem[]; [k: string]: unknown } }>();
    const lastSharedTxAt = new Map<string, number>();
    const pendingSharedTx = new Map<string, { fans: Set<string>; dueAt: number }>();
    let sharedTxTimer: ReturnType<typeof setTimeout> | undefined;

    const flushPendingWrites = () => {
      if (pendingThreads.size) {
        const entries = [...pendingThreads.values()];
        pendingThreads.clear();
        for (const { key, data } of entries) {
          try { patchQueryData<OFMessage[]>(qc, key, () => data); }
          catch (err) {
            console.error("[inbox-rt] flush thread failed", err);
            void qc.invalidateQueries({ queryKey: key, exact: true, refetchType: "none" });
          }
        }
      }
      if (pendingSeeds.size) {
        const entries = [...pendingSeeds.values()];
        pendingSeeds.clear();
        for (const { key, data } of entries) {
          try { qc.setQueryData(key, data); }
          catch (err) {
            console.error("[inbox-rt] flush seed failed", err);
            void qc.invalidateQueries({ queryKey: key, exact: true, refetchType: "none" });
          }
        }
      }
    };
    const offBatch = eventBus.onBatchEnd?.(flushPendingWrites);

    const scheduleSharedTx = () => {
      if (sharedTxTimer !== undefined) { clearTimeout(sharedTxTimer); sharedTxTimer = undefined; }
      if (!pendingSharedTx.size) return;
      let minDue = Infinity;
      for (const entry of pendingSharedTx.values()) if (entry.dueAt < minDue) minDue = entry.dueAt;
      sharedTxTimer = setTimeout(flushSharedTx, Math.max(16, minDue - Date.now()));
    };

    const flushSharedTx = () => {
      sharedTxTimer = undefined;
      if (!pendingSharedTx.size) return;
      const now = Date.now();
      const due: [string, Set<string>][] = [];
      for (const [aid, entry] of pendingSharedTx) {
        if (entry.dueAt > now) continue;
        pendingSharedTx.delete(aid);
        due.push([aid, entry.fans]);
      }
      if (due.length) {
        notifyManager.batch(() => {
          for (const [aid, fans] of due) {
            lastSharedTxAt.set(aid, now);
            invalidateAccountSpendRevenue(qc, aid, fans);
          }
        });
      }
      scheduleSharedTx();
    };

    const invalidateFanRevenue = (accountId: string, fanId: FanId, extra?: () => void) => {
      notifyManager.batch(() => {
        invalidateFanSpecificRevenue(qc, accountId, fanId);
        extra?.();
        const now = Date.now();
        const last = lastSharedTxAt.get(accountId) ?? -Infinity;
        const elapsed = now - last;
        if (elapsed >= TX_COALESCE_MS) {
          lastSharedTxAt.set(accountId, now);
          invalidateAccountSpendRevenue(qc, accountId, new Set([String(fanId)]));
        } else {
          let entry = pendingSharedTx.get(accountId);
          if (!entry) {
            entry = { fans: new Set(), dueAt: last + TX_COALESCE_MS };
            pendingSharedTx.set(accountId, entry);
            scheduleSharedTx();
          }
          entry.fans.add(String(fanId));
        }
      });
    };

    const offMsg = eventBus.on("api2_chat_message", (env: EventEnvelope) => {
      const row = allowedRef.current.get(String(env.__account_id));
      const target = resolveChatTarget(env as unknown as ChatMessageEvent);
      if (!target) return;
      const { accountId, fanId, isOutbound, msg, fromId } = target;
      const fromUser = msg.fromUser!;

      // The SSE all-scope carries other owners' models; drop them once the roster is known (empty = still loading).
      const allowed = allowedRef.current;
      if (allowed.size > 0 && !allowed.has(accountId)) return;

      if (row?.managerPath) invalidateFanvueChat(qc, accountId, fanId, "inactive");

      const owned = allowedRef.current.has(accountId);
      const priorRow = owned ? findFanChatRow(qc, accountId, fanId) : null;
      const eventAt = toUtcIso(msg.createdAt);
      const evtMs = Date.parse(eventAt);
      // An event older than the cached last message is a replay: it must not reorder, bump unread or become `prior`.
      const isStale = rowNewerThan(priorRow, evtMs);

      if (isOutbound) {
        void qc.invalidateQueries({ queryKey: scheduledSendsKey(accountId, fanId) });
      }

      const media = msg.media ?? [];
      const price = Number(msg.price ?? 0) || 0;
      const candidate: OFMessage = {
        id: msg.id,
        text: msg.text ?? "",
        fromUser: { id: fromId, name: fromUser.name ?? fromUser.username ?? "" },
        createdAt: eventAt,
        media,
        mediaCount: Math.max(msg.mediaCount ?? 0, media.length),
        price,
        ...(msg.giphyId && { giphyId: msg.giphyId }),
        ...(msg.isTip && { isTip: true, tipAmount: msg.tipAmount }),
        ...(msg.isOpened && { isOpened: true }),
        ...(msg.replyToMessageId != null && { replyToMessageId: msg.replyToMessageId }),
        ...(msg.replyToMessage && { replyToMessage: msg.replyToMessage }),
      };

      // A tip arrives as a normal inbound DM (isTip, price>0); the ledger ingest reconciles the amount later.
      if (!isOutbound && msg.isTip && price > 0) {
        invalidateFanRevenue(accountId, fanId);
      }

      if (!isStale && !isOutbound && owned) warmNotified({ accountId, fanId, msg: candidate, patchedIn: true });
      const batching = !!eventBus.inBatch?.();
      const threadKey = ["messages", accountId, fanId];
      const threadHash = hashKey(threadKey);
      const thread = qc.getQueryCache().get<OFMessage[]>(threadHash);
      const visible = !(typeof document !== "undefined" && document.hidden);
      const onScreen = !!thread?.isActive() && visible;
      let bubbleAdded = false;
      if (thread && (thread.state.data !== undefined || thread.state.fetchStatus === "fetching"
          || thread.isActive())) {
        const cur = pendingThreads.get(threadHash)?.data ?? thread.state.data ?? [];
        const next = isOutbound ? insertOutboundEcho(cur, candidate) : insertMsg(cur, candidate);
        bubbleAdded = onScreen && next !== cur;
        if (next !== cur) {
          if (batching) pendingThreads.set(threadHash, { key: threadKey, data: next });
          else patchQueryData<OFMessage[]>(qc, threadKey, () => next);
        }
      }
      const arrival = !isOutbound && owned ? arrivalOf(env) : undefined;
      const probes: DmProbe[] = [
        ["dm.row", attrIs("data-fan-row", `${accountId}:${fanId}`) + attrIs("data-last-msg-id", String(candidate.id))],
        ["dm.bubble", attrIs("data-msg-id", String(candidate.id))],
      ];

      if (isStale) {
        if (arrival) dm.track(accountId, arrival, { visible, rowMoved: false, bubbleAdded }, probes);
        return;
      }
      const isFanRow = fanRowMatcher(accountId, fanId);
      const bumpRow = (existing: OFChatItem | null): OFChatItem | null => {
        const lastId = existing?.lastMessage?.id;
        if (lastId != null && String(lastId) === String(candidate.id)) return null;
        const base: OFChatItem = existing ?? ({
          __accountId: accountId,
          withUser: isOutbound ? { id: fanId, name: "" } : {
            id: fanId, name: fromUser.name, username: fromUser.username, displayName: fromUser.displayName,
          },
        } as OFChatItem);
        const keepUnread = isOutbound || onScreen;
        return {
          ...base,
          hasUnread: keepUnread ? (base.hasUnread ?? false) : true,
          unreadMessagesCount: keepUnread
            ? (base.unreadMessagesCount ?? 0)
            : (base.unreadMessagesCount ?? 0) + 1,
          lastMessage: {
            id: candidate.id as number,
            text: candidate.text,
            createdAt: candidate.createdAt,
            mediaCount: candidate.mediaCount ?? 0,
            fromUser: candidate.fromUser,
            ...(candidate.isTip && { isTip: true }),
          },
        };
      };

      qc.getQueryCache().findAll({ queryKey: ["chats-local-seed"] }).forEach((q) => {
        const data = (pendingSeeds.get(q.queryHash)?.data ?? q.state.data) as { list?: OFChatItem[]; [k: string]: unknown } | undefined;
        if (!data?.list) return;
        const seedAccount = q.queryKey[2];
        if (seedAccount != null && String(seedAccount) !== accountId) return;
        const existing = data.list.find(isFanRow) ?? null;
        if (rowNewerThan(existing, evtMs)) return;
        const row = bumpRow(existing);
        if (!row) return;
        const nextSeed = { ...data, list: [row, ...data.list.filter((c) => !isFanRow(c))] };
        if (batching) pendingSeeds.set(q.queryHash, { key: q.queryKey, data: nextSeed });
        else qc.setQueryData(q.queryKey, nextSeed);
      });

      let accepted = false;
      patchChatCaches(qc, accountId, (data, { key, observed, replay }) => {
        const view = decodeChatsKey(key);
        const pages = bumpChatPages(data.pages, isFanRow, (existing) => {
          const held = replay && (rowNewerThan(existing, evtMs)
            || (rowNewerThan(existing, evtMs - 1) && compareFanIds(candidate.id, existing?.lastMessage?.id) <= 0));
          if (existing) return held ? null : bumpRow(existing);
          if (replay || (isOutbound && view.filter === "unread")) return null;
          const inserted = bumpRow(priorRow) ?? priorRow;
          return inserted && viewAdmits(view, inserted) ? inserted : null;
        });
        if (observed && !replay && pages !== data.pages) accepted = true;
        return pages === data.pages ? data : { ...data, pages };
      });

      if (owned && !isOutbound && accepted) names.add(accountId, fanId, [fromUser, priorRow?.withUser]);
      if (arrival) dm.track(accountId, arrival, { visible, rowMoved: accepted, bubbleAdded }, probes);
    });

    const offReply = eventBus.on("chat_responded", (env: EventEnvelope) => {
      const accountId = env.__account_id ?? null;
      const fanId = (env.chat_responded as { fan_id?: FanId } | undefined)?.fan_id ?? null;
      if (!accountId || !isValidFanId(fanId)) return;
      const allowed = allowedRef.current;
      if (allowed.size > 0 && !allowed.has(accountId)) return;
      void refreshFanSent(qc, accountId, fanId);
      void qc.invalidateQueries({ predicate: (q) => isMsgAttributionKey(q.queryKey, accountId, fanId) });
      const reply = parseReply(env.chat_responded);
      if (reply) applyCachedReply(qc, accountId, reply);
    });

    const offTx = eventBus.on("transaction_recorded", (env: EventEnvelope) => {
      const accountId = env.__account_id ?? null;
      const tx = env.transaction_recorded as { fan_id?: FanId } | undefined;
      const fanId = tx?.fan_id ?? null;
      if (!accountId || !isValidFanId(fanId)) return;
      const allowed = allowedRef.current;
      if (allowed.size > 0 && !allowed.has(accountId)) return;
      invalidateFanRevenue(accountId, fanId, () => {
        void qc.invalidateQueries({ queryKey: ["messages", accountId, fanId] });
      });
    });

    const offVault = eventBus.on("vault_history_changed", (env: EventEnvelope) => {
      const accountId = env.__account_id ?? null;
      const fanId = (env.vault_history_changed as { fan_id?: FanId } | undefined)?.fan_id ?? null;
      if (!accountId || !isValidFanId(fanId)) return;
      const allowed = allowedRef.current;
      if (allowed.size > 0 && !allowed.has(accountId)) return;
      void qc.invalidateQueries({ queryKey: vaultHistoryKey(accountId, fanId) });
    });

    const offGap = eventBus.on("chat_gap_filled", (env: EventEnvelope) => {
      const accountId = env.__account_id ?? null;
      const fanId = (env.chat_gap_filled as { fan_id?: FanId } | undefined)?.fan_id ?? null;
      if (!accountId || !isValidFanId(fanId)) return;
      const allowed = allowedRef.current;
      if (allowed.size > 0 && !allowed.has(accountId)) return;
      rereadHeads.call(accountId);
      const queryKey = ["messages", accountId, fanId];
      void qc.invalidateQueries({ queryKey, exact: true, refetchType: "none" });
      if (qc.getQueryCache().find({ queryKey, exact: true })?.isActive()) {
        void prefetchChatMessages(qc, accountId, fanId, { yieldOnOpen: false, user: true, staleTime: 0 });
      }
    });

    const offDeleted = eventBus.on("chat_message_deleted", (env: EventEnvelope) => {
      const accountId = env.__account_id ?? null;
      const del = env.chat_message_deleted as { id?: FanId; fan_id?: FanId } | undefined;
      const id = del?.id ?? null;
      const fanId = del?.fan_id ?? null;
      if (!accountId || !isValidFanId(id) || !isValidFanId(fanId)) return;
      const allowed = allowedRef.current;
      if (allowed.size > 0 && !allowed.has(accountId)) return;
      flushPendingWrites();
      if (allowed.get(accountId)?.managerPath) invalidateFanvueChat(qc, accountId, fanId, "inactive");
      tombstoneMessage(accountId, id);
      const threads = qc.getQueryCache().findAll({
        queryKey: ["messages", accountId],
        predicate: (q) => String(q.queryKey[2]) === String(fanId),
      });
      const thread = threads.map((q) => q.state.data as OFMessage[] | undefined).find((d) => d?.length);
      const fallback = previewAfterDelete(thread, id);
      const isFan = fanRowMatcher(accountId, fanId);
      const matches = (row: OFChatItem) => isFan(row) && sameUserId(row.lastMessage?.id, id);
      let hit = false;
      patchChatCaches(qc, accountId, (data, { replay }) => {
        const pages = data.pages.map((page) => page.rows.some(matches) ? {
          ...page, rows: page.rows.map((row) => matches(row) ? { ...row, lastMessage: fallback } : row),
        } : page);
        const changed = pages.some((page, i) => page !== data.pages[i]);
        if (changed && !replay) hit = true;
        return changed ? { ...data, pages } : data;
      });
      if (hit) refetchLists.call(accountId);
      threads.forEach((q) => patchQueryData<OFMessage[]>(qc, q.queryKey, (prev) => prev && evictMessage(prev, id)));
    });

    return () => {
      names.clear();
      dm.stop();
      badgeTimers.forEach((timer) => clearTimeout(timer));
      refetchLists.cancel();
      rereadHeads.cancel();
      clearTimeout(sharedTxTimer);
      if (pendingSharedTx.size) {
        const stale = [...pendingSharedTx.entries()];
        pendingSharedTx.clear();
        for (const [aid, { fans }] of stale) invalidateAccountSpendRevenue(qc, aid, fans, "none");
      }
      offBatch?.();
      offRead(); offMsg(); offReply(); offTx(); offVault(); offGap(); offDeleted();
    };
  }, [qc, roster, refreshOne]);
}
