"use client";

import { useEffect, useMemo, useRef, useState, type Dispatch, type RefObject } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { ChevronLeft, RefreshCw, Settings, Settings2 } from "lucide-react";

import { useScope } from "@/contexts/ScopeContext";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import { useNotificationSettings } from "@/hooks/useNotificationSettings";
import { useMarkAllOfNotifsRead, useMarkNotifRead, useMarkOfNotifsRead } from "@/hooks/useOfNotifCount";
import { POPUP_Z, useFixedAnchor, useHydrated } from "@/hooks/usePopupDismiss";
import { useSplitInboxConfigs } from "@/hooks/useSplitInbox";
import { tabCount, type NotifCounts } from "@/lib/notifCounts";
import { MoneyRailRestoreButton } from "@/components/MoneyRail";
import { AgencyFeed, AgencyKindSwitches } from "@/components/AgencyNotifications";
import { accountCan } from "@/lib/platform";
import { fanInboxGroup } from "@/lib/splitInbox";
import { cn } from "@/lib/utils";
import { ProRow, ProRowsSkeleton } from "./NotificationProRow";
import { FAN_TABS_FULL_LABEL } from "@/components/chat/useFanTabs";
import { usePushState } from "@/lib/webPush";
import { PUSH_HINT, pushHintShown } from "./OsPingSettings";
import { NotifSettingsPane } from "./NotifSettingsPane";
import {
  ALL_FILTER,
  mapOfTypeToKey,
  readNotifHistory,
  readNotifResponded,
  respondedAfter,
  writeNotifFilterId,
  type CachedNotification,
} from "@/lib/notifSettings";
import {
  type BellAction, type BellPane, type BellState, markAllControl, ofListOnScreen,
} from "./notificationBellReducer";
import {
  FILTERS, FeedStatus, NOTIF_ALL_CAP, NoFeedNote, PRO_FILTERS, Row, useAccountLabelMap, useFeedName, useNotificationFeed,
  type Filter, type MergedItem, type NotificationItem,
} from "./NotificationFeed";
import { rowIds } from "@/lib/moneyRailStorage";
import { historyShown } from "./toastStore";
import type { BellAgencyTab, NotificationBellClassNames, OpenNotificationFan } from "./NotificationBell";

const PRO_ICON = "size-8 shrink-0 grid place-items-center rounded-md text-fg-dim hover:text-fg";

function paneTabs(feedName: string, agency: BellAgencyTab | undefined): (readonly [BellPane, string, number])[] {
  return [
    ["of", feedName, 0],
    ...(agency ? [["agency", "Agency", agency.unread] as const] : []),
    ["settings", "Settings", 0],
  ];
}

export function NotificationBellPanel({
  bell,
  dispatch,
  proProps,
  agency,
  countAccountId,
  counts,
  refetchCount,
  closePanel,
  anchorRef,
  panelRef,
}: {
  bell: BellState;
  dispatch: Dispatch<BellAction>;
  proProps: { onOpenFan?: OpenNotificationFan; classNames: NotificationBellClassNames } | null;
  agency?: BellAgencyTab;
  countAccountId: string | null;
  counts: NotifCounts;
  refetchCount: () => Promise<unknown>;
  closePanel: () => void;
  anchorRef: RefObject<HTMLElement | null>;
  panelRef: RefObject<HTMLDivElement | null>;
}) {
  const pro = proProps !== null;
  const filters = pro ? PRO_FILTERS : FILTERS;
  const { open, pane, tabsFull } = bell;
  const hydrated = useHydrated();
  const topbarPos = useFixedAnchor(anchorRef, open && !pro, true);
  const { accountId } = useScope();
  const activeAccounts = useActiveAccounts();
  const filter = filters.find((f) => f.id === bell.filter) ?? filters[0];
  const pickFilter = (f: Filter) => {
    dispatch({ type: "filter", id: f.id });
    if (!pro) writeNotifFilterId(f.id, "topbar");
  };
  const push = usePushState();
  const openFan = proProps?.onOpenFan;
  const { settings } = useNotificationSettings();

  const feed = useNotificationFeed(filter.type, ofListOnScreen(bell), undefined, true);
  const { accountIds, historyAccountIds } = feed;
  const feedName = useFeedName(historyAccountIds);

  const allModels = pro && !accountId;
  const liveIds = useMemo(
    () => activeAccounts.filter((a) => !a.session_dead_at).map((a) => a.id), [activeAccounts]);
  const { marking, markAll, status: markStatus } = useMarkAllOfNotifsRead();
  const rosterReady = useAccounts().data != null;
  const { ids: markIds, shown: markShown } = useMemo(
    () => markAllControl(liveIds, activeAccounts), [liveIds, activeAccounts]);

  const markAccountId = accountId && liveIds.includes(accountId)
    && accountCan(activeAccounts, accountId, "notifications_read") ? accountId : null;
  const markOfNotifsRead = useMarkOfNotifsRead();
  const listShown = ofListOnScreen(bell) && !feed.loading && !feed.error && feed.reads.some((r) => r.count !== undefined);
  useEffect(() => {
    if (bell.markRead !== "due" || filter.id !== ALL_FILTER || !listShown || !rosterReady) return;
    dispatch({ type: "markReadSent" });
    if (markAccountId) void markOfNotifsRead(markAccountId);
  }, [bell.markRead, filter.id, listShown, rosterReady, markAccountId, markOfNotifsRead, dispatch]);
  const markNotifRead = useMarkNotifRead();
  const readsFor = useRef<string | null>(null);
  useEffect(() => {
    if (!bell.readsDue.length) {
      readsFor.current = null;
      return;
    }
    readsFor.current ??= accountId ?? null;
    if (!accountId || accountId !== readsFor.current) {
      readsFor.current = null;
      dispatch({ type: "readsSent" });
      return;
    }
    if (!markAccountId || !listShown) return;
    readsFor.current = null;
    dispatch({ type: "readsSent" });
    for (const tab of bell.readsDue) if (counts[tab] !== 0) void markNotifRead(markAccountId, { tab });
  }, [bell.readsDue, accountId, markAccountId, listShown, markNotifRead, dispatch, counts]);
  const openRow = (m: MergedItem) => {
    if (m.n.isRead === false && m.n.id != null) {
      void markNotifRead(m.accountId, { id: m.n.id, key: mapOfTypeToKey(m.n.type) });
    }
  };

  const [historyTick, bumpHistory] = useState(0);
  useEffect(() => {
    if (!open) return;
    const bump = () => bumpHistory((n) => n + 1);
    window.addEventListener("chatterly:notif-history", bump);
    return () => window.removeEventListener("chatterly:notif-history", bump);
  }, [open]);

  const { merged, hasHistory } = useMemo(() => {
    if (!open) return { merged: [], hasHistory: false };
    const acc: MergedItem[] = [...feed.rows];
    const seenIds = new Set<string>();
    for (const m of acc) for (const id of rowIds(m.n)) seenIds.add(`${m.accountId}:${id}`);
    const history = readNotifHistory();
    const wantKey = filter.id === ALL_FILTER ? null : filter.id;
    let hasHistory = false;
    for (const aid of historyAccountIds) {
      const items: CachedNotification[] = history[aid] ?? [];
      hasHistory ||= items.length > 0;
      for (const c of items) {
        if (historyShown(c, (id) => seenIds.has(`${aid}:${id}`))) continue;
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
    const visible = acc.slice(0, NOTIF_ALL_CAP);
    if (!pro) return { merged: visible, hasHistory };
    const responded = readNotifResponded();
    const merged = visible.map((m) => ({
      ...m,
      n: { ...m.n, respondedBy: respondedAfter(responded, m.accountId, (m.n.user || m.n.fromUser)?.id, m.ts) },
    }));
    return { merged, hasHistory };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [feed.rows, historyAccountIds, filter.id, historyTick, open, pro]);

  const splitAccountIds = useMemo(
    () => (open && pane === "of" ? [...new Set(merged.map((m) => m.accountId))].sort() : []),
    [open, pane, merged],
  );
  const splitConfigs = useSplitInboxConfigs(splitAccountIds);

  const anyLoading = feed.loading;
  const firstError = feed.error;
  const showAccountTag = historyAccountIds.length > 1;
  const accountLabel = useAccountLabelMap(activeAccounts);
  if (!open) return null;
  const refresh = () => {
    if (feed.refresh() && countAccountId) void refetchCount();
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

  if (proProps) {
    return (
      <div
        ref={panelRef}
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
              <button type="button" aria-label="Refresh" title="Refresh" disabled={feed.fetching} aria-busy={feed.fetching} onClick={refresh} className={PRO_ICON}>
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
        ) : accountIds.length === 0 && !hasHistory ? (
          <NoFeedNote />
        ) : (
          <>
            <div className="no-scrollbar flex shrink-0 gap-4 overflow-x-auto border-b border-[var(--inf-rule,var(--color-border))] px-4 pt-2.5 pb-3">
              {PRO_FILTERS.map((f) => {
                const on = filter.id === f.id;
                const n = tabCount(counts, f.id);
                return (
                  <button
                    key={f.id}
                    type="button"
                    data-track="notif-filter"
                    aria-pressed={on}
                    onClick={() => pickFilter(f)}
                    className={cn(
                      "relative h-7 shrink-0 rounded-full px-4 text-[15px] font-medium",
                      on ? "bg-accent text-white" : "bg-border text-fg hover:text-accent",
                    )}
                  >
                    {f.id === ALL_FILTER ? feedName : f.label}
                    {n > 0 && (
                      <span
                        aria-label={`${n} unread`}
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
                  inboxGroup={fanInboxGroup((m.n.user || m.n.fromUser)?.id, splitConfigs.get(m.accountId))}
                  onOpenFan={openFan && ((tab) => {
                    openRow(m);
                    dispatch({ type: "tabsFull", full: openFan(tab) === "full" });
                  })}
                  isLast={i === merged.length - 1}
                />
              ))}
            </div>
          </>
        )}
      </div>
    );
  }

  const agencyPanel = agency ? (agency.panel !== undefined ? agency.panel : <AgencyFeed />) : undefined;
  const agencySettings = agency ? (agency.settings !== undefined ? agency.settings : <AgencyKindSwitches />) : undefined;

  const panel = (
    <div
      ref={panelRef}
      style={topbarPos ?? undefined}
      className={cn(
        "fixed max-h-[calc(var(--vvh,100dvh)*0.7)] sm:w-[380px] sm:max-w-[calc(100vw-16px)] sm:max-h-[480px]",
        !topbarPos && "inset-x-2 top-[var(--chrome-top)] sm:inset-x-auto sm:right-2",
        "bg-panel border border-border rounded-lg shadow-xl flex flex-col",
        POPUP_Z,
      )}
    >
      <div role="tablist" aria-label="Notification feeds" className="flex gap-1 border-b border-border p-2">
        {paneTabs(feedName, agency).map(([id, label, n]) => (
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
        <NotifSettingsPane agency={agencySettings} />
      ) : pane === "agency" ? (
        <div className="flex-1 overflow-y-auto"
          onClick={(e) => { if ((e.target as Element).closest("a[href]")) closePanel(); }}>{agencyPanel}</div>
      ) : accountIds.length === 0 && !hasHistory ? (
        <NoFeedNote />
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
            <FeedStatus loading={anyLoading} error={firstError} empty={merged.length === 0} />
            {merged.map((m, i) => (
              <Row
                key={`${m.accountId}:${m.n.id ?? i}`}
                n={m.n}
                accountId={m.accountId}
                accountLabel={showAccountTag ? (accountLabel.get(m.accountId) ?? null) : null}
                inboxGroup={fanInboxGroup((m.n.user || m.n.fromUser)?.id, splitConfigs.get(m.accountId))}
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
  );
  return hydrated ? createPortal(panel, document.body) : panel;
}
