"use client";


import { ExternalLink } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";

import { usePlatformAccounts } from "@/hooks/useAccounts";
import { AccountAvatarPicture, type AvatarAccount } from "@/components/ui/AccountAvatarPicture";
import { freshestFirst, type SpendBatchResp } from "@/hooks/useFanSpend";
import { fanActivityFrom, type TransactionRow } from "@/hooks/useLastPurchases";
import { ofUserNameKey } from "@/hooks/useOFUser";
import type { FanId } from "@/lib/fanId";
import { MP } from "@/lib/messagesPro";
import { fanDeepLinkHref } from "@/lib/popoutRoute";
import type { OFChatItem } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { scheduleDeferredNotify } from "@/lib/frameNotify";
import { OpenInNewWindowMenu } from "./OpenInNewWindowMenu";
import { chatsKeyCoversAnyAccount } from "./chatSurfaceLive";
import { preloadChatSurface } from "./LazyChatSurface";
import { UnreadMiniBadge } from "./UnreadMiniBadge";
import { ROW_BADGE_LABEL, type RowBadge, rowBadges } from "./fanRowBadges";
import type { Seen } from "./isFanOnline";
import { FanOnlineDot } from "./OnlineDot";
import { FAN_TABS_FULL_LABEL, fanTabKey, useFanTabs, useFanTabsCloseRule, type FanTab } from "./useFanTabs";

const G = MP.fanTabs;
const O = MP.ours.FanTabs;

const FACT_HEADS = new Set(["chats", "of-user", "fan-spend", "last-purchases"]);

type TabFacts = { row: OFChatItem | undefined; profile: Seen | undefined; unread: number | null; signal: RowBadge | null };

const EMPTY_FACTS = new Map<string, TabFacts>();

function tabFactsFrom(qc: QueryClient, tabs: FanTab[]): Map<string, TabFacts> {
  if (tabs.length === 0) return EMPTY_FACTS;
  const now = Date.now();
  const keys = new Set(tabs.map((t) => fanTabKey(t.accountId, t.fanId)));
  const tabAccounts = new Set(tabs.map((t) => t.accountId));
  const rows = new Map<string, OFChatItem>();
  for (const q of freshestFirst(qc, ["chats"])) {
    if (!chatsKeyCoversAnyAccount(q.queryKey, tabAccounts)) continue;
    for (const p of (q.state.data as { pages?: { rows?: OFChatItem[] }[] } | undefined)?.pages ?? []) {
      for (const c of p.rows ?? []) {
        const key = fanTabKey(c.__accountId ?? "", c.withUser.id);
        if (keys.has(key) && !rows.has(key)) {
          rows.set(key, c);
          if (rows.size === keys.size) break;
        }
      }
      if (rows.size === keys.size) break;
    }
    if (rows.size === keys.size) break;
  }
  const spend = new Map<string, SpendBatchResp["spend"][string]>();
  for (const q of freshestFirst(qc, ["fan-spend"])) {
    const aid = String(q.queryKey[1]);
    if (!tabAccounts.has(aid)) continue;
    for (const [fid, entry] of Object.entries((q.state.data as SpendBatchResp | undefined)?.spend ?? {})) {
      const key = fanTabKey(aid, fid);
      if (keys.has(key) && !spend.has(key)) {
        spend.set(key, entry);
        if (spend.size === keys.size) break;
      }
    }
    if (spend.size === keys.size) break;
  }
  const aids = Array.from(tabAccounts);
  const activity = fanActivityFrom(aids.map((aid) => [aid, qc.getQueryData<TransactionRow[]>(["last-purchases", aid])] as const));

  const out = new Map<string, TabFacts>();
  for (const t of tabs) {
    const key = fanTabKey(t.accountId, t.fanId);
    const row = rows.get(key);
    const entry = spend.get(key);
    const profile = qc.getQueryData<Seen>(ofUserNameKey(t.accountId, t.fanId));
    const badges = rowBadges({
      lastPpvPurchase: activity.lastPpvPurchase.get(key) ?? null,
      lastMessageAt: row?.lastMessage?.createdAt,
      subscriptionStatus: entry?.subscription_status ?? null,
      expiredAt: entry?.expired_at ?? null,
      autoRenewOff: row?.withUser?.autoRenewOff,
    }, now);
    const count = row?.unreadMessagesCount ?? 0;
    out.set(key, {
      row,
      profile,
      unread: count > 0 ? count : row?.hasUnread ? null : 0,
      signal: badges[0] ?? null,
    });
  }
  return out;
}

function sameTabFacts(a: Map<string, TabFacts>, b: Map<string, TabFacts>): boolean {
  if (a === b) return true;
  if (a.size !== b.size) return false;
  for (const [k, fa] of a) {
    const fb = b.get(k);
    if (!fb) return false;
    if (fa.unread !== fb.unread || fa.signal !== fb.signal) return false;
    if (fa.profile?.lastSeen !== fb.profile?.lastSeen) return false;
    if (Boolean(fa.row?.isOnline) !== Boolean(fb.row?.isOnline)) return false;
    if ((fa.row?.withUser as Seen | undefined)?.lastSeen !== (fb.row?.withUser as Seen | undefined)?.lastSeen) return false;
  }
  return true;
}

function factQueryRelevant(key: readonly unknown[], tabAccounts: Set<string>, tabKeys: Set<string>): boolean {
  const head = key[0];
  if (typeof head !== "string" || !FACT_HEADS.has(head)) return false;
  if (head === "of-user") {
    return key.length >= 3 && tabKeys.has(fanTabKey(String(key[1] ?? ""), key[2] as FanId));
  }
  if (head === "fan-spend" || head === "last-purchases") {
    return tabAccounts.has(String(key[1] ?? ""));
  }
  if (head === "chats") {
    return chatsKeyCoversAnyAccount(key, tabAccounts);
  }
  return true;
}

function queryTabKeys(data: unknown, tabKeys: Set<string>): Set<string> {
  const found = new Set<string>();
  const pages = (data as { pages?: { rows?: OFChatItem[] }[] } | undefined)?.pages;
  if (!pages) return found;
  for (const p of pages) {
    for (const c of p.rows ?? []) {
      const key = fanTabKey(c.__accountId ?? "", c.withUser.id);
      if (tabKeys.has(key)) found.add(key);
    }
  }
  return found;
}

function chatsEventTouchesTab(
  query: object,
  data: unknown,
  tabKeys: Set<string>,
  prev: Map<string, TabFacts>,
  seenByQuery: WeakMap<object, Set<string>>,
): boolean {
  const pages = (data as { pages?: { rows?: OFChatItem[] }[] } | undefined)?.pages;
  const nextKeys = new Set<string>();
  let rowChanged = false;
  if (pages) {
    for (const p of pages) {
      for (const c of p.rows ?? []) {
        const key = fanTabKey(c.__accountId ?? "", c.withUser.id);
        if (!tabKeys.has(key)) continue;
        nextKeys.add(key);
        if (c !== prev.get(key)?.row) rowChanged = true;
      }
    }
  }
  const prevKeys = seenByQuery.get(query);
  seenByQuery.set(query, nextKeys);
  if (rowChanged) return true;
  if (!prevKeys) return nextKeys.size > 0;
  if (prevKeys.size !== nextKeys.size) return true;
  for (const k of prevKeys) if (!nextKeys.has(k)) return true;
  return false;
}

function useTabFacts(tabs: FanTab[]): Map<string, TabFacts> {
  const qc = useQueryClient();
  const [state, setState] = useState<{ tabs: FanTab[]; facts: Map<string, TabFacts> }>(
    () => ({ tabs, facts: tabFactsFrom(qc, tabs) }),
  );
  const current = tabs.length === 0
    ? EMPTY_FACTS
    : state.tabs === tabs
      ? state.facts
      : tabFactsFrom(qc, tabs);
  useEffect(() => {
    if (tabs.length === 0) {
      setState((prev) => (prev.tabs === tabs && prev.facts.size === 0 ? prev : { tabs, facts: EMPTY_FACTS }));
      return;
    }
    const tabAccounts = new Set(tabs.map((t) => t.accountId));
    const tabKeys = new Set(tabs.map((t) => fanTabKey(t.accountId, t.fanId)));
    const seenByQuery = new WeakMap<object, Set<string>>();
    let lastFacts = EMPTY_FACTS;
    let alive = true;
    let queued = false;
    const sync = () => {
      const next = tabFactsFrom(qc, tabs);
      lastFacts = next;
      setState((prev) => (prev.tabs === tabs && sameTabFacts(prev.facts, next) ? prev : { tabs, facts: next }));
    };
    const unsub = qc.getQueryCache().subscribe((e) => {
      if (e.type !== "added" && e.type !== "updated" && e.type !== "removed") return;
      if (e.type === "updated" && e.action.type !== "success" && e.action.type !== "setState") return;
      if (!factQueryRelevant(e.query.queryKey, tabAccounts, tabKeys)) return;
      if (e.query.queryKey[0] === "chats") {
        if (e.type === "removed") {
          const had = seenByQuery.get(e.query);
          seenByQuery.delete(e.query);
          if (!had || had.size === 0) return;
        } else if (!chatsEventTouchesTab(e.query, e.query.state.data, tabKeys, lastFacts, seenByQuery)) {
          return;
        }
      }
      if (queued) return;
      queued = true;
      scheduleDeferredNotify(() => {
        queued = false;
        if (alive) sync();
      });
    });
    for (const q of qc.getQueryCache().findAll({ queryKey: ["chats"] })) {
      if (chatsKeyCoversAnyAccount(q.queryKey, tabAccounts)) {
        seenByQuery.set(q, queryTabKeys(q.state.data, tabKeys));
      }
    }
    sync();
    return () => {
      alive = false;
      unsub();
    };
  }, [qc, tabs]);
  return current;
}

const SIGNAL_TONE: Partial<Record<RowBadge, string>> = { New: "text-info", Off: "text-[var(--inf-accent-text,var(--color-accent))]" };

export function FanTabs({
  activeKey, creatorId = null, showCreatorAvatar = false, filter, canClose, locked = false, lockedTitle, onActivate, onClosed,
}: {
  activeKey: string | null;
  creatorId?: string | null;
  showCreatorAvatar?: boolean;
  filter?: (tab: FanTab) => boolean;
  canClose?: (key: string) => boolean;
  locked?: boolean;
  lockedTitle?: string;
  onActivate: (tab: FanTab) => void;
  onClosed: (next: FanTab | null) => void;
}) {
  const { tabs: allTabs } = useFanTabs(creatorId);
  const tabs = useMemo(() => (filter ? allTabs.filter(filter) : allTabs), [allTabs, filter]);
  const creators = usePlatformAccounts();
  const facts = useTabFacts(tabs);
  const creatorById = useMemo(() => new Map(creators.map((a) => [a.id, a])), [creators]);
  const creatorName = (accountId: string) => creatorById.get(accountId)?.nickname || accountId;
  const creatorOf = (accountId: string): AvatarAccount =>
    creatorById.get(accountId) ?? { id: accountId, nickname: accountId, color: "#666" };

  const stripRef = useRef<HTMLDivElement | null>(null);
  const tabRefs = useRef(new Map<string, HTMLButtonElement>());

  const focusAfterClose = useCallback((next: FanTab | null) => {
    if (next) tabRefs.current.get(fanTabKey(next.accountId, next.fanId))?.focus();
    else stripRef.current?.focus();
  }, []);
  const closeTab = useFanTabsCloseRule({ activeKey, creatorId, onClosed, onClosedHere: focusAfterClose, canClose });

  return (
    <div
      ref={stripRef}
      role="tablist"
      aria-label="Fan tabs strip"
      tabIndex={-1}
      onWheel={(e) => { if (e.deltaY && !e.deltaX) e.currentTarget.scrollLeft += e.deltaY; }}
      className={cn(G.strip, "relative flex flex-1 min-w-0 items-end overflow-x-auto no-scrollbar")}
    >
      {tabs.map((t) => {
        const key = fanTabKey(t.accountId, t.fanId);
        const active = key === activeKey;
        const f = facts.get(key);
        const signal = f?.signal ?? null;
        const switchDisabled = locked && !active;
        const closeDisabled = locked && active;
        return (
          <OpenInNewWindowMenu key={key} href={fanDeepLinkHref(t.accountId, t.fanId)}>
            <div
              className={cn(
                G.tab,
                "inline-flex flex-none items-center whitespace-nowrap",
                active ? "bg-[var(--inf-fan-tab-on,var(--color-bg-elev-2))] text-fg" : "bg-[var(--inf-fan-tab,var(--color-panel))] text-fg-dim hover:bg-[var(--inf-fan-tab-on,var(--color-bg-elev-2))] hover:text-fg",
              )}
            >
              <FanOnlineDot
                accountId={t.accountId}
                fanId={t.fanId}
                row={f?.row}
                profile={f?.profile}
                placement="inline"
                className={cn(G.dot, "flex-none")}
              />
              <button
                ref={(el) => {
                  if (el) tabRefs.current.set(key, el);
                  else tabRefs.current.delete(key);
                }}
                type="button"
                role="tab"
                data-track="fan-tab"
                aria-selected={active}
                disabled={switchDisabled}
                onPointerEnter={preloadChatSurface}
                onFocus={preloadChatSurface}
                onPointerDown={preloadChatSurface}
                onClick={() => { if (!switchDisabled) onActivate(t); }}
                title={switchDisabled && lockedTitle ? lockedTitle : `${t.name} · ${creatorName(t.accountId)}`}
                className={cn(O.tabPick, "flex flex-1 min-w-0 items-center justify-center disabled:opacity-50 disabled:cursor-not-allowed")}
              >
                {showCreatorAvatar && (
                  <span
                    aria-hidden
                    data-testid="fan-tab-creator-avatar"
                    data-account-id={t.accountId}
                    className={cn(O.creatorAvatar, "overflow-hidden flex-none")}
                  >
                    <AccountAvatarPicture account={creatorOf(t.accountId)} letters={2} initialClassName={O.creatorAvatarInitial} />
                  </span>
                )}
                <span className="min-w-0 truncate">{t.name}</span>
                {f && f.unread !== 0 && <UnreadMiniBadge count={f.unread} />}
                {signal && " "}
                {signal && (
                  <span
                    role="img"
                    aria-label={ROW_BADGE_LABEL[signal]}
                    title={ROW_BADGE_LABEL[signal]}
                    className={cn("flex-none", SIGNAL_TONE[signal])}
                  >
                    {signal}
                  </span>
                )}
              </button>
              <button
                type="button"
                data-track="fan-tab-close"
                disabled={closeDisabled}
                onClick={() => closeTab(key)}
                // Sibling of the tab, not nested: a button cannot nest in a button.
                aria-label={`Close ${t.name}`}
                title={closeDisabled && lockedTitle ? lockedTitle : "Close tab"}
                className={cn(G.close, "flex-none inline-flex items-center justify-center bg-[var(--inf-tab-close,var(--color-muted))] text-[var(--inf-tab-close-x,var(--color-bg))] hover:brightness-125 disabled:opacity-40 disabled:cursor-not-allowed")}
              >
                <span aria-hidden>✕</span>
              </button>
            </div>
          </OpenInNewWindowMenu>
        );
      })}
    </div>
  );
}

export function OpenInNewTabButton({ accountId, fanId, name }: {
  accountId: string;
  fanId: FanId;
  name: string;
}) {
  const { open, full, employeeKey } = useFanTabs();
  return (
    <button
      type="button"
      onPointerEnter={preloadChatSurface}
      onFocus={preloadChatSurface}
      onPointerDown={preloadChatSurface}
      onClick={() => open({ accountId, fanId, name })}
      disabled={employeeKey === null || full}
      title={full
        ? FAN_TABS_FULL_LABEL
        : "Pin this chat as a tab so you can switch between conversations without losing it"}
      className={cn(MP.chatHeader.openNew, "hidden md:flex items-center whitespace-nowrap text-[var(--inf-accent-text,var(--color-accent))] hover:bg-bg-elev-1 disabled:opacity-50 disabled:cursor-not-allowed")}
    >
      <ExternalLink aria-hidden className={MP.chatHeader.openNewIcon} />
      <span className={MP.chatHeader.labelText}>Open in new tab</span>
    </button>
  );
}
