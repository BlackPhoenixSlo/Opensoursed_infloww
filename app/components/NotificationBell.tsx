"use client";


import { useCallback, useEffect, useMemo, useReducer, useRef, useState, type ReactNode } from "react";
import { useQueries } from "@tanstack/react-query";
import Link from "next/link";
import { Bell, ChevronLeft, RefreshCw, Settings, Settings2 } from "lucide-react";

import { useScope } from "@/contexts/ScopeContext";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import { useNotificationSettings } from "@/hooks/useNotificationSettings";
import { useCachedOfNotifSum, useMarkAllOfNotifsRead, useMarkOfNotifsRead, useOfNotifCount } from "@/hooks/useOfNotifCount";
import { useOfReadGate } from "@/hooks/useOfReadGate";
import { gateOptions, onScreenGate } from "@/lib/ofReadGate";
import { MoneyRailRestoreButton } from "@/components/MoneyRail";
import { relay } from "@/lib/relay";
import { accountCan } from "@/lib/platform";
import { proxyImage } from "@/lib/mediaUrl";
import { cn } from "@/lib/utils";
import { EmptyState } from "@/components/ui/infloww";
import { Bell01Line } from "@/components/shell/inflowwIcons";
import { HEADER_TILE, HEADER_TILE_ICON } from "@/components/shell/headerTile";
import { FanOnlineDot } from "@/components/chat/OnlineDot";
import { ProRow, ProRowsSkeleton } from "./NotificationProRow";
import { FAN_TABS_FULL_LABEL, type FanTab } from "@/components/chat/useFanTabs";
import type { NotificationUser } from "@/lib/moneyRailStorage";
import { notificationHref, onNotificationClick } from "@/lib/notificationLink";
import { usePushState } from "@/lib/webPush";
import { PUSH_HINT, pushHintShown } from "./OsPingSettings";
import { NotifSettingsPane } from "./NotifSettingsPane";
import {
  NOTIF_ARRIVED_EVENT,
  NOTIF_CLEARED_EVENT,
  dispatchNotifCleared,
  mapOfTypeToKey,
  readNotifFilterId,
  readNotifHistory,
  readNotifResponded,
  respondedAfter,
  writeNotifFilterId,
  type CachedNotification,
  type NotifTypeKey,
} from "@/lib/notifSettings";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  type BellPane, arrivalTabs, initBell, markAllControl, notificationBellReducer, ofListOnScreen, OPEN_AGENCY_EVENT,
} from "./notificationBellReducer";
import { NOTIF_PAGE_SIZE, fmtTime, notifPath, parseList, renderText } from "@/lib/notifText";

export type Filter = {
  id: string;
  label: string;
  type: string | null;
};
export const FILTERS: Filter[] = [
  { id: "all",         label: "All",           type: null         },
  { id: "subscribed",  label: "Subscriptions", type: "subscribed" },
  { id: "purchases",   label: "Purchases",     type: "purchases"  },
  { id: "tip",         label: "Tips",          type: "tip"        },
  { id: "commented",   label: "Comments",      type: "commented"  },
  { id: "mentioned",   label: "Mentions",      type: "mentioned"  },
  { id: "favorited",   label: "Likes",         type: "favorited"  },
  { id: "message",     label: "Messages",      type: "message"    },
];

export const PRO_FILTERS: Filter[] = [
  { id: "subscribed", label: "Subscriptions", type: "subscribed" },
  { id: "tip",        label: "Tips",          type: "tip"        },
  { id: "purchases",  label: "Purchases",     type: "purchases"  },
  { id: "all",        label: "OnlyFans",      type: null         },
];
const PRO_IDS = PRO_FILTERS.map((f) => f.id);
const PRO_ICON = "size-8 shrink-0 grid place-items-center rounded-md text-fg-dim hover:text-fg";
const TOPBAR_IDS = FILTERS.map((f) => f.id);

export interface NotificationItem {
  id?: number | string;
  type?: string;
  text?: string;
  description?: string;
  createdAt?: string;
  user?: NotificationUser;
  fromUser?: NotificationUser;
  replacePairs?: Record<string, string>;
  respondedBy?: string;
  [k: string]: unknown;
}

export interface MergedItem {
  n: NotificationItem;
  accountId: string;
  ts: number;
}

export const NOTIF_ALL_CAP = 50;

export { NOTIF_PAGE_SIZE, notifPath, parseList } from "@/lib/notifText";

const NO_IDS: readonly string[] = [];
const LIST_ROOTS = ["notif-list"] as const;

export interface NotificationFeedRead {
  accountId: string;
  offset: number;
  count: number | undefined;
}

export function useNotificationFeed(
  type: string | null,
  enabled: boolean,
  pages?: Readonly<Record<string, number>>,
  gated = false,
) {
  const { accountId } = useScope();
  const activeAccounts = useActiveAccounts();
  const accountIds = useMemo<string[]>(() => {
    const ids = accountId ? [accountId] : activeAccounts.map((a) => a.id);
    if (!gated) return ids;
    const dead = new Set(activeAccounts.filter((a) => a.session_dead_at).map((a) => a.id));
    return ids.filter((id) => !dead.has(id));
  }, [accountId, activeAccounts, gated]);
  const gateOf = useOfReadGate(gated ? accountIds : NO_IDS, LIST_ROOTS);
  const targets = accountIds.flatMap((aid) =>
    Array.from({ length: Math.max(1, pages?.[aid] ?? 1) }, (_, i) => ({ aid, offset: i * NOTIF_PAGE_SIZE })));

  const queries = useQueries({
    queries: targets.map(({ aid, offset }) => ({
      queryKey: (offset === 0 ? ["notif-list", aid, type] : ["notif-list", aid, type, offset]) as readonly unknown[],
      queryFn: async () => parseList(await relay.get(notifPath(type, offset), { accountId: aid })),
      enabled,
      staleTime: 30_000,
      refetchOnWindowFocus: false,
      ...(gated ? gateOptions(onScreenGate(gateOf(aid))) : {}),
    })),
  });

  // the query array is a fresh reference every render; per-query update timestamps change only with the data
  const dataSig = queries.map((q) => q.dataUpdatedAt).join(",");
  const targetSig = `${type}:` + targets.map((t) => `${t.aid}@${t.offset}`).join(",");

  const rows = useMemo<MergedItem[]>(() => {
    const acc: MergedItem[] = [];
    const seen = new Set<string>();
    queries.forEach((q, i) => {
      const aid = targets[i]?.aid;
      if (!aid) return;
      const keys: string[] = [];
      for (const n of q.data ?? []) {
        const key = `${aid}:${n.id}`;
        if (n.id != null && seen.has(key)) continue;
        if (n.id != null) keys.push(key);
        acc.push({ n, accountId: aid, ts: n.createdAt ? Date.parse(n.createdAt) || 0 : 0 });
      }
      for (const key of keys) seen.add(key);
    });
    return acc.sort((a, b) => b.ts - a.ts);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dataSig, targetSig]);

  const reads: NotificationFeedRead[] = targets.map((t, i) => ({
    accountId: t.aid,
    offset: t.offset,
    count: queries[i]?.data?.length,
  }));

  return {
    accountIds,
    rows,
    reads,
    loading: enabled && queries.some((q) => q.isLoading),
    error: queries.find((q) => q.error)?.error as Error | undefined,
    refetch: () => { for (const q of queries) if (q.error) void q.refetch(); },
    refresh: () => { for (const q of queries) void q.refetch(); },
  };
}

export type NotifSize = "bell" | "page";

const NO_SESSIONS = "No active sessions. Capture one in Manage creators to see notifications.";

export function NoSessionsNote({ size = "bell" }: { size?: NotifSize }) {
  if (size === "page") {
    return (
      <EmptyState
        className="py-16"
        text={NO_SESSIONS}
        action={<Link href="/creators" className="text-[14px] text-accent hover:text-accent-hover">Manage creators</Link>}
      />
    );
  }
  return <div className="p-4 text-xs text-fg-dim">{NO_SESSIONS}</div>;
}

export function FeedStatus({ loading, error, empty, size = "bell", onRetry }: {
  loading: boolean;
  error: Error | undefined;
  empty: boolean;
  size?: NotifSize;
  onRetry?: () => void;
}) {
  if (size === "page") {
    if (loading) {
      return (
        <div role="status" aria-label="Loading notifications" className="space-y-px overflow-hidden rounded-[12px]">
          {[0, 1, 2].map((i) => <Skeleton key={i} className="h-[60px] w-full rounded-none" />)}
        </div>
      );
    }
    if (error) {
      return (
        <EmptyState className="py-16" kind="error" text={error.message || "Failed to load notifications."} onRetry={onRetry} />
      );
    }
    return empty ? <EmptyState className="py-16" text="No notifications" /> : null;
  }
  return (
    <>
      {loading && (
        <div className="p-4 text-xs text-fg-dim">Loading…</div>
      )}
      {error && !loading && (
        <div className="p-4 text-xs text-err">
          {error.message || "Failed to load notifications."}
        </div>
      )}
      {!loading && empty && !error && (
        <div className="p-4 text-xs text-fg-dim">No notifications.</div>
      )}
    </>
  );
}

export type OpenNotificationFan = (tab: FanTab) => "opened" | "exists" | "full" | null;

export interface NotificationBellClassNames {
  button: string;
  icon: string;
  badge: string;
  panel: string;
}

export interface BellAgencyTab {
  unread: number;
  panel: ReactNode;
  settings: ReactNode;
}

export type NotificationBellProps =
  | {
      variant?: "topbar";
      agency?: BellAgencyTab;
    }
  | {
      variant: "messages-pro";
      onOpenFan?: OpenNotificationFan;
      classNames: NotificationBellClassNames;
    };

function paneTabs(agency: BellAgencyTab | undefined): (readonly [BellPane, string, number])[] {
  return [
    ["of", "OnlyFans", 0],
    ...(agency ? [["agency", "Agency", agency.unread] as const] : []),
    ["settings", "Settings", 0],
  ];
}

export function NotificationBell(props: NotificationBellProps = {}) {
  const proProps = props.variant === "messages-pro" ? props : null;
  const pro = proProps !== null;
  const agency = props.variant === "messages-pro" ? undefined : props.agency;
  const filters = pro ? PRO_FILTERS : FILTERS;
  // safe against hydration mismatch: the dropdown (only reader of `filter`) is closed at SSR time
  const [bell, dispatch] = useReducer(notificationBellReducer, pro ? PRO_IDS : TOPBAR_IDS,
    (ids) => initBell(readNotifFilterId(), ids));
  if (!agency && bell.pane === "agency") dispatch({ type: "pane", pane: "of" });
  const { open, pane, tabsFull } = bell;
  const { accountId } = useScope();
  const activeAccounts = useActiveAccounts();
  const filter = filters.find((f) => f.id === bell.filter) ?? filters[0];
  const pickFilter = (f: Filter) => {
    dispatch({ type: "filter", id: f.id });
    writeNotifFilterId(f.id);
  };
  const push = usePushState();
  const openFan = proProps?.onOpenFan;
  const ref = useRef<HTMLDivElement | null>(null);
  const { settings } = useNotificationSettings();

  const feed = useNotificationFeed(filter.type, ofListOnScreen(bell), undefined, true);
  const targetAccountIds = feed.accountIds;

  const hasAgency = !!agency;
  useEffect(() => {
    if (!hasAgency) return;
    const onOpenAgency = () => dispatch({ type: "openAgency" });
    window.addEventListener(OPEN_AGENCY_EVENT, onOpenAgency);
    return () => window.removeEventListener(OPEN_AGENCY_EVENT, onOpenAgency);
  }, [hasAgency]);

  useEffect(() => {
    const onArrived = (e: Event) =>
      dispatch({ type: "arrived", tabs: pro ? arrivalTabs((e as CustomEvent<string | null>).detail, PRO_IDS) : undefined });
    const onCleared = () => dispatch({ type: "cleared" });
    window.addEventListener(NOTIF_ARRIVED_EVENT, onArrived);
    window.addEventListener(NOTIF_CLEARED_EVENT, onCleared);
    return () => {
      window.removeEventListener(NOTIF_ARRIVED_EVENT, onArrived);
      window.removeEventListener(NOTIF_CLEARED_EVENT, onCleared);
    };
  }, [pro]);

  const countAccountId = pro && !activeAccounts.some((a) => a.id === accountId && a.session_dead_at) ? accountId : null;
  const { count: scopedCount, refetch: refetchCount } = useOfNotifCount(countAccountId);
  const allModels = pro && !accountId;
  const liveIds = useMemo(
    () => activeAccounts.filter((a) => !a.session_dead_at).map((a) => a.id), [activeAccounts]);
  const allModelsCount = useCachedOfNotifSum(allModels ? liveIds : NO_IDS);
  const proCount = allModels ? allModelsCount : scopedCount;
  const { marking, markAll, status: markStatus } = useMarkAllOfNotifsRead();
  const rosterReady = useAccounts().data != null;
  const { ids: markIds, shown: markShown } = useMemo(
    () => markAllControl(liveIds, activeAccounts), [liveIds, activeAccounts]);

  // a Dead-session Creator is not read
  const markAccountId = accountId && liveIds.includes(accountId)
    && accountCan(activeAccounts, accountId, "notifications_read") ? accountId : null;
  const markOfNotifsRead = useMarkOfNotifsRead();
  const listShown = ofListOnScreen(bell) && !feed.loading && !feed.error && feed.reads.some((r) => r.count !== undefined);
  useEffect(() => {
    // OF mark-read once per open, only after the list it acks is answered and on screen
    if (bell.markRead !== "due" || !listShown || !rosterReady) return;
    dispatch({ type: "markReadSent" });
    if (markAccountId) void markOfNotifsRead(markAccountId);
  }, [bell.markRead, listShown, rosterReady, markAccountId, markOfNotifsRead]);

  const openPanel = () => {
    dispatch({ type: "open", agencyUnread: agency?.unread ?? 0 });
    dispatchNotifCleared();
  };
  const closePanel = useCallback(() => {
    dispatch({ type: "close" });
    if (countAccountId) void refetchCount();
  }, [countAccountId, refetchCount]);
  const togglePanel = () => (open ? closePanel() : openPanel());

  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => {
      const t = e.target as Element;
      if (!ref.current?.contains(t) && !t.closest?.("[data-emoji-popover]")) closePanel();
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") closePanel(); };
    document.addEventListener("pointerdown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, closePanel]);

  const [historyTick, bumpHistory] = useState(0);
  useEffect(() => {
    if (!open) return;
    const bump = () => bumpHistory((n) => n + 1);
    const onStorage = (e: StorageEvent) => {
      if (e.key === "chatterly:notif-history:v1") bump();
    };
    window.addEventListener("chatterly:notif-history", bump);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("chatterly:notif-history", bump);
      window.removeEventListener("storage", onStorage);
    };
  }, [open]);

  const merged = useMemo<MergedItem[]>(() => {
    const acc: MergedItem[] = [...feed.rows];
    const seenIds = new Set<string>();
    for (const m of acc) if (m.n.id != null) seenIds.add(`${m.accountId}:${m.n.id}`);
    const history = readNotifHistory();
    if (pro) {
      const responded = readNotifResponded();
      for (const [i, m] of acc.entries()) {
        if (m.n.respondedBy !== undefined) continue;
        const by = respondedAfter(responded, m.accountId, (m.n.user || m.n.fromUser)?.id, m.ts);
        if (by !== undefined) acc[i] = { ...m, n: { ...m.n, respondedBy: by } };
      }
    }
    const wantKey: NotifTypeKey | null = filter.id === "all"
      ? null
      : (filter.id as NotifTypeKey);
    for (const aid of targetAccountIds) {
      const items: CachedNotification[] = history[aid] ?? [];
      for (const c of items) {
        if (seenIds.has(`${aid}:${c.id}`)) continue;
        const key = c.typeKey ?? mapOfTypeToKey(c.type);
        if (wantKey && key !== wantKey) continue;
        const ts = c.createdAt ? Date.parse(c.createdAt) || 0 : 0;
        const n: NotificationItem = {
          id: c.id,
          type: c.type,
          text: c.text,
          createdAt: c.createdAt,
          user: c.user,
          replacePairs: c.replacePairs,
          respondedBy: c.respondedBy,
        };
        acc.push({ n, accountId: aid, ts });
      }
    }
    acc.sort((a, b) => b.ts - a.ts);
    return acc.slice(0, NOTIF_ALL_CAP);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [feed.rows, targetAccountIds, filter.id, historyTick, pro]);

  const anyLoading = feed.loading;
  const firstError = feed.error;
  const showAccountTag = targetAccountIds.length > 1;
  const accountLabel = useAccountLabelMap(activeAccounts);
  const total = bell.arrivals + (agency?.unread ?? 0);
  const refresh = () => {
    feed.refresh();
    if (countAccountId) void refetchCount();
  };
  const markAllButton = allModels && markShown && (
    <button
      type="button"
      disabled={marking || markIds.length === 0}
      aria-busy={marking}
      onClick={() => void markAll(markIds)}
      className="shrink-0 px-2 py-0.5 text-[12px] font-semibold text-accent hover:underline disabled:opacity-50 disabled:no-underline"
    >
      {marking ? "Marking…" : "Mark all read"}
    </button>
  );
  const markStatusNote = allModels && markStatus && (
    <span role="status" className="px-4 py-1 text-[11px] text-err">{markStatus}</span>
  );
  const pushHint = pushHintShown(settings, push) && (
    <button
      type="button"
      onClick={() => dispatch({ type: "pane", pane: "settings" })}
      className="w-full px-3 py-1.5 border-b border-border text-left text-[11px] text-warn hover:bg-bg-elev-1"
    >
      {PUSH_HINT}
    </button>
  );
  const tabsFullNote = tabsFull && (
    <div role="status" className="px-3 py-2 border-b border-border text-xs text-warn">
      {FAN_TABS_FULL_LABEL}
    </div>
  );

  return (
    <div className={pro ? "flex flex-1" : "relative"} ref={ref}>
      {proProps ? (
        <button
          type="button"
          onClick={togglePanel}
          className={cn(proProps.classNames.button, "relative flex flex-1 items-center justify-center bg-[var(--inf-online,var(--color-ok))] text-white hover:opacity-90")}
        >
          <Bell aria-hidden className={proProps.classNames.icon} />
          Notifications{" "}
          {proCount > 0 && (
            <span className={cn(proProps.classNames.badge, "absolute grid place-items-center border-white/70 bg-[var(--inf-online,var(--color-ok))] text-white")}>{proCount}</span>
          )}
        </button>
      ) : (
      <button
        type="button"
        onClick={togglePanel}
        className={cn(HEADER_TILE, "px-2")}
        title="Notifications"
        aria-label="Notifications"
        aria-expanded={open}
      >
        <Bell01Line aria-hidden className={HEADER_TILE_ICON} />
        {total > 0 && (
          <span data-testid="bell-count" className="min-w-5 h-5 px-1.5 grid place-items-center rounded-full bg-pink text-white text-[12px] font-medium leading-none tabular-nums">
            {total > 99 ? "99+" : total}
          </span>
        )}
      </button>
      )}
      {open && proProps && (
        <div
          role="dialog"
          aria-label="Notifications"
          className={cn(
            proProps.classNames.panel,
            "absolute z-50 flex flex-col overflow-hidden rounded-[12px] border border-border bg-[var(--inf-notif-panel,var(--color-panel))] shadow-xl",
          )}
        >
          <div className="flex items-center gap-1 px-4 pt-3 pb-1">
            {pane === "settings" && (
              <button
                type="button"
                aria-label="Back to notifications"
                onClick={() => dispatch({ type: "pane", pane: "of" })}
                className={cn(PRO_ICON, "-ml-2")}
              >
                <ChevronLeft aria-hidden className="size-5" />
              </button>
            )}
            <h2 className="min-w-0 flex-1 truncate text-[16px] font-semibold text-fg">Notifications</h2>
            {pane === "of" && (
              <>
                {markAllButton}
                <button type="button" aria-label="Refresh" title="Refresh" onClick={refresh} className={PRO_ICON}>
                  <RefreshCw aria-hidden className="size-4.5" />
                </button>
                <button
                  type="button"
                  aria-label="Notification settings"
                  title="Settings"
                  onClick={() => dispatch({ type: "pane", pane: "settings" })}
                  className={cn(PRO_ICON, "-mr-2")}
                >
                  <Settings aria-hidden className="size-4" />
                </button>
              </>
            )}
          </div>
          {pane === "settings" ? (
            <NotifSettingsPane />
          ) : targetAccountIds.length === 0 ? (
            <NoSessionsNote />
          ) : (
            <>
              <div className="no-scrollbar flex shrink-0 gap-4 overflow-x-auto border-b border-[var(--inf-rule,var(--color-border))] px-4 pt-2.5 pb-3">
                {PRO_FILTERS.map((f) => {
                  const on = filter.id === f.id;
                  const n = bell.tabArrivals[f.id] ?? 0;
                  return (
                    <button
                      key={f.id}
                      type="button"
                      aria-pressed={on}
                      onClick={() => pickFilter(f)}
                      className={cn(
                        "relative h-7 shrink-0 rounded-full px-4 text-[15px] font-medium",
                        on ? "bg-accent text-white" : "bg-border text-fg hover:text-accent",
                      )}
                    >
                      {f.label}
                      {n > 0 && (
                        <span
                          aria-label={`${n} new`}
                          className="absolute -top-2.5 -right-2.5 min-w-5.5 h-5.5 px-1 grid place-items-center rounded-full border border-white/70 bg-[var(--inf-online,var(--color-ok))] text-[12px] leading-none text-white tabular-nums"
                        >
                          {n > 99 ? "99+" : n}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
              {markStatusNote}
              <MoneyRailRestoreButton />
              {pushHint}
              <div className="min-h-0 flex-1 overflow-y-auto">
                {tabsFullNote}
                {anyLoading
                  ? <ProRowsSkeleton />
                  : <FeedStatus loading={false} error={firstError} empty={merged.length === 0} />}
                {merged.map((m, i) => (
                  <ProRow
                    key={`${m.accountId}:${m.n.id ?? i}`}
                    n={m.n}
                    accountId={m.accountId}
                    accountLabel={showAccountTag ? (accountLabel.get(m.accountId) ?? null) : null}
                    onOpenFan={openFan && ((tab) => dispatch({ type: "tabsFull", full: openFan(tab) === "full" }))}
                  />
                ))}
              </div>
            </>
          )}
        </div>
      )}
      {open && !proProps && (
        <div className={cn(
          "fixed inset-x-2 top-[var(--chrome-top)] w-auto max-h-[70vh] sm:absolute sm:inset-x-auto sm:right-0 sm:top-auto sm:mt-1 sm:w-[380px] sm:max-h-[480px]",
          "bg-panel border border-border rounded-lg shadow-xl z-40 flex flex-col",
        )}>
          <div role="tablist" aria-label="Notification feeds" className="flex gap-1 border-b border-border p-2">
            {paneTabs(agency).map(([id, label, n]) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={pane === id}
                onClick={() => dispatch({ type: "pane", pane: id })}
                className={cn(
                  "h-7 px-3 inline-flex items-center gap-1.5 rounded-md text-xs font-medium",
                  pane === id ? "bg-nav-surface text-fg" : "text-fg-dim hover:text-fg",
                )}
              >
                {id === "settings" && <Settings2 aria-hidden className="w-3.5 h-3.5" />}
                {label}
                {n > 0 && <span className="min-w-4 h-4 px-1 grid place-items-center rounded-full bg-pink text-white text-[10px] leading-none tabular-nums">{n > 99 ? "99+" : n}</span>}
              </button>
            ))}
          </div>
          {pane === "settings" ? (
            <NotifSettingsPane agency={agency?.settings} />
          ) : pane === "agency" ? (
            <div className="flex-1 overflow-y-auto"
              onClick={(e) => { if ((e.target as Element).closest("a[href]")) closePanel(); }}>{agency?.panel}</div>
          ) : targetAccountIds.length === 0 ? (
            <NoSessionsNote />
          ) : (
            <>
              <div className="border-b border-border p-2 flex items-start gap-1">
                <div className="flex flex-wrap gap-1 flex-1 min-w-0">
                  {FILTERS.map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      onClick={() => pickFilter(f)}
                      className={
                        "px-3 py-2 text-xs min-h-[36px] sm:px-2 sm:py-0.5 sm:text-[11px] sm:leading-normal sm:min-h-0 rounded-full border " +
                        (filter.id === f.id
                          ? "bg-accent text-white border-accent"
                          : "border-border text-fg-dim hover:text-fg hover:bg-bg-elev-1")
                      }
                    >
                      {f.label}
                    </button>
                  ))}
                </div>
              </div>
              <MoneyRailRestoreButton />
              {pushHint}
              <div className="flex-1 overflow-y-auto">
                {tabsFullNote}
                <FeedStatus loading={anyLoading} error={firstError} empty={merged.length === 0} />
                {merged.map((m, i) => (
                  <Row
                    key={`${m.accountId}:${m.n.id ?? i}`}
                    n={m.n}
                    accountId={m.accountId}
                    accountLabel={showAccountTag ? (accountLabel.get(m.accountId) ?? null) : null}
                  />
                ))}
              </div>
            </>
          )}
          {pane === "of" && (
            <Link
              href="/notifications"
              onClick={closePanel}
              className="block border-t border-border px-3 py-2 text-center text-xs font-semibold text-accent hover:bg-bg-elev-1/40"
            >
              See all
            </Link>
          )}
        </div>
      )}
    </div>
  );
}

export function Row({
  n, accountId, accountLabel, size = "bell",
}: {
  n: NotificationItem;
  accountId: string;
  accountLabel: string | null;
  size?: NotifSize;
}) {
  const user = n.user || n.fromUser || {};
  const avatar = proxyImage(user.avatar ?? null, accountId);
  const text = renderText(n.text || n.description || "", n.replacePairs, "");
  const href = notificationHref(accountId, user);
  const page = size === "page";
  const body = (
    <>
      <div className="relative shrink-0">
        <div className={cn(
          "rounded-full overflow-hidden grid place-items-center",
          page ? "w-9 h-9 bg-bg-elev-2" : "w-7 h-7 bg-bg-elev-1",
        )}>
          {avatar ? (
            <img src={avatar} alt="" loading="lazy" decoding="async" className="w-full h-full object-cover" />
          ) : (
            <span className={cn(page ? "text-[14px]" : "text-[10px]", "text-fg-dim")}>
              {(user.name || user.username || "?").slice(0, 1).toUpperCase()}
            </span>
          )}
        </div>
        {user.id != null && <FanOnlineDot accountId={accountId} fanId={user.id} />}
      </div>
      <div className="min-w-0 flex-1">
        <div className={cn(page ? "text-[14px]" : "text-[12px]", "text-fg leading-snug")}>
          {user.name && (
            <span className={cn("font-medium", page && "text-white [html[data-theme=light]_&]:text-fg")}>{user.name} </span>
          )}
          <span className={page ? undefined : "text-fg-dim"}>{text}</span>
        </div>
        <div className={cn(
          "mt-0.5 flex items-center gap-1.5",
          page ? "text-[12px] text-muted" : "text-[10px] text-fg-dim",
        )}>
          <span>{fmtTime(n.createdAt)}</span>
          {accountLabel && (
            <>
              <span>·</span>
              <span className={page
                ? "rounded-[4px] bg-bg-elev-2 px-1.5 text-[11px] text-fg-dim"
                : "px-1 rounded bg-bg-elev-1 border border-border"}>{accountLabel}</span>
            </>
          )}
        </div>
      </div>
    </>
  );
  const responded = typeof n.respondedBy === "string" ? n.respondedBy : null;
  const footed = responded != null;
  const divider = page ? "border-b border-border last:border-b-0" : "border-b border-border/60 last:border-b-0";
  const cls = page
    ? cn("min-h-[60px] px-4 py-3 flex items-start gap-3 hover:bg-bg-elev-2", !footed && divider)
    : cn("px-3 py-2 flex items-start gap-2.5 hover:bg-bg-elev-1/40", !footed && divider);
  const row = href ? (
    <a
      href={href}
      className={cls}
      onClick={(e) => {
        dispatchNotifCleared();
        onNotificationClick(e, href);
      }}
    >
      {body}
    </a>
  ) : (
    <div className={cls}>{body}</div>
  );
  if (!footed) return row;
  return (
    <div className={divider}>
      {row}
      <div className="pr-3 pb-2 pl-12 text-xs text-fg-dim">
        <span className="font-medium text-fg">{responded || "A teammate"}</span> has responded
      </div>
    </div>
  );
}

export function useAccountLabelMap(accounts: ReturnType<typeof useActiveAccounts>): Map<string, string> {
  return useMemo(() => {
    const m = new Map<string, string>();
    for (const a of accounts) m.set(a.id, a.nickname || a.id);
    return m;
  }, [accounts]);
}
