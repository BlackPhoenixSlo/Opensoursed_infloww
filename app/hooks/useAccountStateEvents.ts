"use client";


import { useEffect } from "react";
import { useQueryClient, type Query, type QueryClient, type QueryKey } from "@tanstack/react-query";
import {
  applyReadFlip, applyRestrictFlip, decodeChatsKey, freshestFanRow, isUnreadList, keyHoldsAccount, parseReadFlip,
  parseRestrictFlip, patchChatCaches, type ChatPages, type ReadFlip, type RestrictFlip,
} from "@/lib/chatsCache";
import { relayNow } from "@/lib/ageClock";
import { fanIdFromParam, type FanId } from "@/lib/fanId";
import { ofUserFullKey, type OFUser } from "@/hooks/useOFUser";
import { eventBus, type EventEnvelope } from "@/lib/events";
import { APPLIED_SETTINGS_KEY } from "@/lib/appliedSettings";
import { ACCOUNTS_PATH, APPLIED_SETTINGS_PATH, CHATTER_ACCOUNTS_PATH } from "@/lib/bootPaths";
import { dropInline, dropInlinePrefix } from "@/lib/inlineBoot";
import { forgetScreenBundles } from "@/lib/screenBundle";
import { resyncInvalidate } from "@/lib/resyncMark";
import { resyncAction } from "@/lib/cellBusReducer";
import { cellMode } from "@/lib/cellFlag";
import { cellScopeToken, refreshCellMap, currentCellMap, onCellMap, onFollowUp } from "@/lib/cellMap";
import { armRead } from "@/lib/ofReadGate";
import { creatorFreshnessKey, dispatchCreatorFreshness } from "@/hooks/useCreatorFreshness";
import { badgeBehind, type CreatorFreshnessState } from "@/lib/creatorFreshness";
import { isUnreadChat } from "@/lib/chatUnread";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { useRosterRef } from "@/hooks/useAccountRow";
import { dispatchRosterBumps } from "@/hooks/useRosterBumps";
import { parseBump } from "@/hooks/rosterBumps";

type Body = Record<string, unknown>;

const byAccount = (key: string, aid: string | undefined): QueryKey => (aid ? [key, aid] : [key]);

const KEYS: Record<string, (aid: string | undefined, body: Body) => QueryKey[]> = {
  // The chatter's own roster too (lib/chatterAccounts): a chatter's tabs show the Disconnected mark from it.
  session_dead: () => [["accounts"], ["chatter", "self", "accounts"], ["app-errors", "recent"]],
  agency_notifications: () => [["agency-notifications"]],  // the owner's centre (AgencyNotifications.tsx)
  account_active: () => [["accounts"], ["chatter"]],
  proxy_switched: () => [["proxies"], ["accounts"]],
  permissions_changed: () => [APPLIED_SETTINGS_KEY],
  scheduled_send_changed: (aid) => [byAccount("scheduled-sends", aid)],
  rule_run_finished: (aid, b) => [
    byAccount("automation-rules", aid),
    ["stats", "automation-runs"],
    ...(b.kind === "scheduled_send" ? [byAccount("scheduled-sends", aid)] : []),
    ...(b.kind === "full_ai_chat" ? [byAccount("full-ai-today", aid)] : []),
    ...(b.status === "error" ? [["app-errors", "recent"]] : []),
  ],
};

export const COALESCE_MS = 2_000;
const COALESCED = new Set(["rule_run_finished", "scheduled_send_changed"]);
export const RESYNC_MIN_MS = 30_000;
export const SALES_MIN_MS = 30_000;
export const DROP_GRACE_MS = 6_000;
const SALES_ROOTS = new Set<unknown>(["stats", "dashboard", "competitor"]);
const refetchedOnSale = (key: QueryKey) =>
  SALES_ROOTS.has(key[0]) && !(key[0] === "stats" && key[1] === "sales-records");

function throttle(fn: () => void, ms: number) {
  let last = -Infinity;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const run = () => { last = Date.now(); fn(); };
  return {
    call: () => {
      const wait = last + ms - Date.now();
      if (wait <= 0) return run();
      timer ??= setTimeout(() => { timer = null; run(); }, wait);
    },
    cancel: () => { if (timer) clearTimeout(timer); },
  };
}
interface WarmBody { notif_count?: number }

export type WarmMark = "write" | "must" | "unless" | "skip";

export function warmMark(
  s: { fetchStatus: string; dataUpdatedAt: number; errorUpdatedAt: number }, hasValue: boolean,
): WarmMark {
  if (s.fetchStatus === "fetching") return "must";
  if (hasValue) return "write";
  return s.dataUpdatedAt > 0 || s.errorUpdatedAt > 0 ? "unless" : "skip";
}

export const MAX_FAN_FLIPS = 2000;

type FanFlipRecord = { at: number; generation: number };
type FlipRecord = { all: number; fans: Map<string, FanFlipRecord> };
const flipStamps = new WeakMap<QueryClient, Map<string, FlipRecord>>();

function takeFlip(qc: QueryClient, accountId: string, flip: ReadFlip, own: boolean): { skip: ReadonlySet<string>; record?: FanFlipRecord } | null {
  const byAccount = flipStamps.get(qc) ?? new Map<string, FlipRecord>();
  flipStamps.set(qc, byAccount);
  const rec: FlipRecord = byAccount.get(accountId) ?? { all: -Infinity, fans: new Map() };
  byAccount.set(accountId, rec);
  // This tab stamps its own write after the answer, later than the Relay's stamp: the Relay's echo records `at`.
  const at = own ? null : flip.at;
  if (at !== null && at < rec.all) return null;
  if (flip.fanId === null) {
    if (at !== null) rec.all = at;
    const skip = new Set<string>();
    for (const [fan, record] of rec.fans) {
      if (at !== null && record.at > at) skip.add(fan);
      else {
        record.generation++;
        if (at !== null || record.at === -Infinity) rec.fans.delete(fan);
      }
    }
    return { skip };
  }
  const fan = String(flip.fanId);
  const record = rec.fans.get(fan) ?? { at: -Infinity, generation: 0 };
  if (at !== null && at < record.at) return null;
  if (at !== null) record.at = at;
  record.generation++;
  if (!rec.fans.delete(fan) && rec.fans.size >= MAX_FAN_FLIPS) rec.fans.delete(rec.fans.keys().next().value!);
  rec.fans.set(fan, record);
  return { skip: new Set(), record };
}

export function fanFlipCountForTests(qc: QueryClient, accountId: string): number {
  return flipStamps.get(qc)?.get(accountId)?.fans.size ?? 0;
}

function cachedFanRow(qc: QueryClient, accountId: string, fanId: FanId) {
  return freshestFanRow(qc.getQueryCache().findAll({ queryKey: ["chats"] })
    .filter((q) => keyHoldsAccount(decodeChatsKey(q.queryKey), accountId))
    .map((q) => q.state.data as ChatPages | undefined), accountId, fanId);
}

export function flipCachedReadState(
  qc: QueryClient, accountId: string, flip: ReadFlip, opts: { own?: boolean } = {},
): FanFlipRecord | undefined {
  const accepted = takeFlip(qc, accountId, flip, !!opts.own);
  if (!accepted) return undefined;
  const source = flip.unread && flip.fanId !== null ? cachedFanRow(qc, accountId, flip.fanId) : null;
  patchChatCaches(qc, accountId, (data, { key, observed, replay }) => applyReadFlip(data, accountId, flip, {
    unreadList: isUnreadList(key), keepRows: observed, source: replay ? null : source, skip: accepted.skip,
  }));
  return accepted.record;
}

export function optimisticRead(
  qc: QueryClient, accountId: string, fanId: FanId,
): { wasUnread: boolean; readLastMessageId: FanId | null; current(): boolean } {
  const source = cachedFanRow(qc, accountId, fanId);
  const record = flipCachedReadState(qc, accountId, { fanId, unread: false, at: relayNow() }, { own: true });
  dispatchRosterBumps(qc, { type: "fanCleared", accountId, fanId: String(fanId) });
  const generation = record?.generation;
  const wasUnread = source ? isUnreadChat(source) : false;
  return {
    wasUnread,
    readLastMessageId: source && !wasUnread && source.lastMessage?.id != null ? source.lastMessage.id : null,
    current: () => record !== undefined && record.generation === generation,
  };
}

export function flipCachedRestrict(qc: QueryClient, accountId: string, flip: RestrictFlip): void {
  patchChatCaches(qc, accountId, (data) => applyRestrictFlip(data, accountId, flip));
  const fanId = fanIdFromParam(String(flip.fanId));
  if (fanId != null) {
    qc.setQueryData<OFUser>(ofUserFullKey(accountId, fanId), (u) =>
      u && !!u.isRestricted !== flip.restricted ? { ...u, isRestricted: flip.restricted } : u);
  }
  void qc.invalidateQueries({ queryKey: ["automation-restrict", accountId] });
}

const ACCOUNTS_LISTS: QueryKey[] = [["accounts"], ["chatter", "self", "accounts"]];

const placedAccounts = () => new Set(currentCellMap()?.accounts.map((a) => a.account_id));

const SSE_POLLED: QueryKey[] = [
  ["scheduled-sends"], ["automation-rules"], ["stats", "automation-runs"],
  ["app-errors", "recent"], ["roster-counts"], ["full-ai-today"],
];

export function useAccountStateEvents(): void {
  const qc = useQueryClient();
  const principalId = usePrincipalId();
  const roster = useRosterRef();
  useEffect(() => {
    dispatchRosterBumps(qc, { type: "reset" });
    const offs = [
      eventBus.on("creator_refreshed", (e: EventEnvelope) => {
        const now = Date.now();
        const b = e.creator_refreshed as { account_id?: unknown; values?: { unread_total?: { n?: unknown } | null } } | undefined;
        const aid = typeof b?.account_id === "string" ? b.account_id : e.__account_id;
        const held = aid ? qc.getQueryData<CreatorFreshnessState>(creatorFreshnessKey(principalId))?.[aid] : undefined;
        const was = held?.values.unread_total?.n;
        dispatchCreatorFreshness(qc, principalId, { type: "refreshed", body: e.creator_refreshed, receivedAt: now });
        // Only a moved count can hold the bumped DM: an amber-only refresh sent before the DM's adjust must not clear the +1.
        const slot = aid ? qc.getQueryData<CreatorFreshnessState>(creatorFreshnessKey(principalId))?.[aid]?.values.unread_total : undefined;
        if (aid && slot && slot.n !== was) dispatchRosterBumps(qc, { type: "settled", accountIds: [aid], since: now });
      }),
      eventBus.on("chat_bumped", (e: EventEnvelope) => {
        const bump = parseBump(e.chat_bumped, e.__account_id, Date.now());
        if (bump) dispatchRosterBumps(qc, bump);
      }),
      eventBus.on("ping", (e: EventEnvelope) => {
        const fresh = e.fresh as Record<string, number>;
        const now = typeof e.ts === "number" ? Math.round(e.ts * 1000) : NaN;
        dispatchCreatorFreshness(qc, principalId, { type: "confirmed", fresh, now, receivedAt: Date.now() });
        if (badgeBehind(qc.getQueryData<CreatorFreshnessState>(creatorFreshnessKey(principalId)), e.badge).length) {
          for (const queryKey of ACCOUNTS_LISTS) void qc.invalidateQueries({ queryKey });
        }
      }),
    ];
    return () => offs.forEach((off) => off());
  }, [qc, principalId]);
  useEffect(() => {
    const dropBootFor = (keys: QueryKey[]) => {
      let dropScreens = false;
      for (const k of keys) {
        if (k[0] === "accounts") { dropInline(ACCOUNTS_PATH); dropScreens = true; }
        else if (k[0] === "chatter") { dropInline(CHATTER_ACCOUNTS_PATH); dropScreens = true; }
        else if (k[0] === APPLIED_SETTINGS_KEY[0]) { dropInline(APPLIED_SETTINGS_PATH); dropScreens = true; }
      }
      if (dropScreens) {
        dropInlinePrefix("/admin/screens/");
        forgetScreenBundles();
      }
    };
    const invalidate = (keys: QueryKey[]) => {
      dropBootFor(keys);
      for (const queryKey of keys) void qc.invalidateQueries({ queryKey });
    };

    const pending = new Map<string, QueryKey>();
    let flushTimer: ReturnType<typeof setTimeout> | null = null;
    const coalesce = (keys: QueryKey[]) => {
      for (const k of keys) pending.set(JSON.stringify(k), k);
      flushTimer ??= setTimeout(() => {
        flushTimer = null;
        const keys = [...pending.values()];
        pending.clear();
        invalidate(keys);
      }, COALESCE_MS);
    };

    const offs = Object.entries(KEYS).map(([type, keysFor]) =>
      eventBus.on(type, (e: EventEnvelope) => {
        const keys = keysFor(e.__account_id, (e[type] ?? {}) as Body);
        if (COALESCED.has(type)) coalesce(keys);
        else invalidate(keys);
      }),
    );

    offs.push(eventBus.on("assignment_changed", () => {
      dropInline(ACCOUNTS_PATH);
      dropInline(CHATTER_ACCOUNTS_PATH);
      dropInline(APPLIED_SETTINGS_PATH);
      dropInlinePrefix("/admin/screens/");
      forgetScreenBundles();
      const assigned = () => invalidate([["accounts"], ["chatter"], ["employees"]]);
      if (cellMode()) void refreshCellMap().then(assigned, assigned);
      else assigned();
    }));

    if (cellMode()) {
      let token = cellScopeToken();
      offs.push(onCellMap(() => {
        const next = cellScopeToken();
        if (next === token) return;
        token = next;
        invalidate([["accounts"], ["chatter", "self", "accounts"]]);
      }));
      offs.push(onFollowUp((accounts, offset, query) =>
        import("@/hooks/useChatList").then((m) => m.followUpCellPage(qc, roster, accounts, offset, query)).catch(() => {})));
    }

    const cache = qc.getQueryCache();
    const warmPending = new Map<string, { queryKey: QueryKey; must: boolean }>();
    let warmTimer: ReturnType<typeof setTimeout> | null = null;
    const markWarm = (q: Query, must: boolean) => {
      const had = warmPending.get(q.queryHash);
      warmPending.set(q.queryHash, { queryKey: q.queryKey, must: must || !!had?.must });
      warmTimer ??= setTimeout(() => {
        warmTimer = null;
        const due = [...warmPending.values()];
        warmPending.clear();
        for (const { queryKey } of due) void qc.invalidateQueries({ queryKey, exact: true });
      }, COALESCE_MS);
    };
    offs.push(cache.subscribe((ev) => {
      if (ev.type !== "updated") return;
      const p = warmPending.get(ev.query.queryHash);
      const a = ev.action;
      if (!p || !((a.type === "success" && !a.manual) || a.type === "error")) return;
      if (p.must) p.must = false;
      else warmPending.delete(ev.query.queryHash);
    }));
    const onWarmed = (e: EventEnvelope) => {
      const aid = e.__account_id;
      if (!aid) return;
      const b = (e.creator_warmed ?? {}) as WarmBody;
      const count = typeof b.notif_count === "number" ? b.notif_count : null;
      const own = [...cache.findAll({ queryKey: ["of-notif-count", aid] }), ...cache.findAll({ queryKey: ["notif-list", aid] })];
      for (const q of own) {
        const mark = warmMark(q.state, q.queryKey[0] === "of-notif-count" && count !== null);
        if (mark === "write") {
          qc.setQueryData(q.queryKey, count);
          warmPending.delete(q.queryHash);
        } else if (mark !== "skip") markWarm(q, mark === "must");
      }
    };
    // Written, then armed: a count written into an unarmed reader's empty entry is that reader's first read.
    offs.push(eventBus.on("creator_warmed", (e: EventEnvelope) => { onWarmed(e); armRead(e.__account_id); }));

    offs.push(eventBus.on("chat_read_changed", (e: EventEnvelope) => {
      const flip = parseReadFlip(e.chat_read_changed);
      if (e.__account_id && flip) flipCachedReadState(qc, e.__account_id, flip);
      if (e.__account_id && flip && !flip.unread) {
        dispatchRosterBumps(qc, {
          type: "fanCleared", accountId: e.__account_id, fanId: flip.fanId === null ? null : String(flip.fanId),
        });
      }
    }));

    offs.push(eventBus.on("chat_responded", (e: EventEnvelope) => {
      const fan = (e.chat_responded as { fan_id?: unknown } | undefined)?.fan_id;
      if (e.__account_id && (typeof fan === "number" || typeof fan === "string")) {
        dispatchRosterBumps(qc, { type: "fanCleared", accountId: e.__account_id, fanId: String(fan) });
      }
    }));

    offs.push(eventBus.on("chat_restrict_changed", (e: EventEnvelope) => {
      const flip = parseRestrictFlip(e.chat_restrict_changed);
      if (e.__account_id && flip) flipCachedRestrict(qc, e.__account_id, flip);
    }));

    const resync = throttle(() => resyncInvalidate(qc), RESYNC_MIN_MS);
    let cellResynced = new Set<string>();
    let controlResynced = false;
    const cellResync = throttle(() => {
      const placed = placedAccounts();
      const accounts = cellResynced;
      const control = controlResynced;
      cellResynced = new Set();
      controlResynced = false;
      const hit = (q: Query) => (control && resyncAction(q.queryKey, new Set(), placed) === "invalidate")
        || (accounts.size > 0 && !(q.queryKey[0] === "chats" && q.queryKey[1] === "all") && q.queryKey[0] !== "notif-list"
          && resyncAction(q.queryKey, accounts, placed) === "invalidate");
      resyncInvalidate(qc, { predicate: hit });
      if (accounts.size) void import("@/hooks/useChatList").then((m) => m.spliceCellHeads(qc, roster, accounts, placed)).catch(() => {});
    }, RESYNC_MIN_MS);
    let moneyResynced = new Set<string>();
    const moneyResync = throttle(() => {
      const accounts = moneyResynced;
      moneyResynced = new Set();
      for (const id of accounts) void qc.invalidateQueries({ queryKey: ["notif-list", id] });
    }, RESYNC_MIN_MS);
    const resyncMoney = (cell: unknown, named: string[]) => {
      const placed = (cellMode() && currentCellMap()?.accounts.filter((a) => a.cell === cell)) || [];
      for (const id of [...named, ...placed.map((a) => a.account_id)]) moneyResynced.add(String(id));
      moneyResync.call();
    };
    offs.push(eventBus.on("resync", (e: EventEnvelope) => {
      const named = Array.isArray(e.accounts) ? e.accounts.map(String) : null;
      dispatchRosterBumps(qc, { type: "reset", accountIds: named?.length ? named : null });
      // A badges stream carries no chat frames: its gap can only have missed badge moves and money frames.
      if (typeof e.cell === "string" && eventBus.badgesOnly(e.cell)) {
        void qc.invalidateQueries({ queryKey: ["roster-counts"] });
        resyncMoney(e.cell, named ?? []);
        return;
      }
      if (!Array.isArray(e.accounts)) return resync.call();
      if (cellMode() && e.accounts.some((id) => !placedAccounts().has(String(id)))) {
        void refreshCellMap().then(() => invalidate([["accounts"]]), () => {});
      }
      if (!e.accounts.length || e.cell === currentCellMap()?.control) controlResynced = true;
      for (const id of e.accounts) cellResynced.add(String(id));
      cellResync.call();
      resyncMoney(e.cell, named ?? []);
    }), resync.cancel, cellResync.cancel, moneyResync.cancel);

    const sale = throttle(
      () => void qc.invalidateQueries({ predicate: (q) => refetchedOnSale(q.queryKey) }), SALES_MIN_MS);
    offs.push(eventBus.on("transaction_recorded", sale.call), sale.cancel);

    const was = new Map<string, boolean>();
    const streamDropTimers = new Map<string, ReturnType<typeof setTimeout>>();
    const resetTimers = new Map<string, ReturnType<typeof setTimeout>>();
    offs.push(eventBus.onStreamState(({ connected, accounts }) => {
      const rid = accounts?.join(",") ?? "";
      if (connected) {
        clearTimeout(resetTimers.get(rid));
        resetTimers.delete(rid);
      } else if (!resetTimers.has(rid)) {
        resetTimers.set(rid, setTimeout(() => {
          resetTimers.delete(rid);
          dispatchRosterBumps(qc, { type: "reset", accountIds: accounts });
        }, DROP_GRACE_MS));
      }
      if (accounts === null) return;
      const id = accounts.join(",");
      if (connected) {
        const pendingDrop = streamDropTimers.get(id);
        if (pendingDrop) {
          clearTimeout(pendingDrop);
          streamDropTimers.delete(id);
        }
      } else if (was.get(id) && !eventBus.isPaused() && !streamDropTimers.has(id)) {
        const placed = placedAccounts();
        const named = new Set(accounts);
        const mine = (roots: QueryKey[]) => (q: Query) => roots.some((r) => r.every((p, i) => q.queryKey[i] === p))
          && resyncAction(q.queryKey, named, placed) === "invalidate";
        streamDropTimers.set(id, setTimeout(() => {
          streamDropTimers.delete(id);
          resyncInvalidate(qc, { predicate: mine(SSE_POLLED) });
        }, DROP_GRACE_MS));
      }
      was.set(id, connected);
    }));

    let wasConnected = false;
    let dropped = false;
    let dropTimer: ReturnType<typeof setTimeout> | null = null;
    offs.push(eventBus.onStateChange((connected) => {
      if (cellMode()) return;
      if (wasConnected && !connected && !eventBus.isPaused()) {
        if (!dropTimer) {
          dropTimer = setTimeout(() => {
            dropTimer = null;
            invalidate(SSE_POLLED);
            dropped = true;
          }, DROP_GRACE_MS);
        }
      }
      if (connected) {
        if (dropTimer) {
          clearTimeout(dropTimer);
          dropTimer = null;
        }
        if (dropped) {
          invalidate([["roster-counts"]]);
          dropped = false;
        }
      }
      wasConnected = connected;
    }));

    return () => {
      offs.forEach((off) => off());
      if (flushTimer) clearTimeout(flushTimer);
      if (warmTimer) clearTimeout(warmTimer);
      if (dropTimer) clearTimeout(dropTimer);
      for (const t of streamDropTimers.values()) clearTimeout(t);
      for (const t of resetTimers.values()) clearTimeout(t);
    };
  }, [qc, roster]);
}
