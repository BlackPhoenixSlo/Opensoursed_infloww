"use client";


import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { CheckCheck, Settings } from "lucide-react";

import { useAccountRows } from "@/hooks/useAccountRow";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import { useMarkAllOfNotifsRead } from "@/hooks/useOfNotifCount";
import { useSplitInboxConfigs } from "@/hooks/useSplitInbox";
import { markAllControl } from "@/components/notificationBellReducer";
import { dispatchNotifCleared } from "@/lib/notifSettings";
import { PLATFORM_NAME, accountPlatform, copyPlatformName, useFallbackPlatform } from "@/lib/platform";
import { fanInboxGroup } from "@/lib/splitInbox";
import { IfBody, IfButton, IfModal, IfTabs, InflowwPageHeader } from "@/components/ui/infloww";
import { NotifSettingsPane } from "@/components/NotifSettingsPane";
import {
  FILTERS,
  FeedStatus,
  NOTIF_ALL_CAP,
  NOTIF_PAGE_SIZE,
  NoFeedNote,
  Row as NotificationRow,
  useAccountLabelMap,
  useNotificationFeed,
} from "@/components/NotificationFeed";

const TABS = FILTERS.map((f) => ({ value: f.id, label: f.label }));

export default function NotificationsPage() {
  const router = useRouter();
  const activeAccounts = useActiveAccounts();
  const accountsLoading = useAccounts().isLoading;
  const [filter, setFilter] = useState(FILTERS[0]);
  const [pages, setPages] = useState<Record<string, number>>({});
  const [settingsOpen, setSettingsOpen] = useState(false);
  const pick = (id: string) => {
    const f = FILTERS.find((x) => x.id === id);
    if (!f) return;
    setFilter(f);
    setPages({});
  };
  const back = () => {
    if (window.history.length <= 1) router.push("/");
    else router.back();
  };

  const pageable = filter.type !== null;
  const feed = useNotificationFeed(filter.type, true, pageable ? pages : undefined);
  const targetAccountIds = feed.accountIds;
  const accountRow = useAccountRows();
  const sidebarPlatform = useFallbackPlatform();
  const platformNames = new Set((targetAccountIds.length > 0 ? targetAccountIds : feed.historyAccountIds).map((id) => {
    const row = accountRow(id) ?? activeAccounts.find((a) => a.id === id);
    return PLATFORM_NAME[row ? accountPlatform(row) : sidebarPlatform];
  }));
  const accountLabel = useAccountLabelMap(activeAccounts);
  const merged = pageable ? feed.rows : feed.rows.slice(0, NOTIF_ALL_CAP);
  const splitAccountIds = useMemo(() => [...new Set(merged.map((m) => m.accountId))].sort(), [merged]);
  const splitConfigs = useSplitInboxConfigs(splitAccountIds);
  const anyLoading = feed.loading || accountsLoading;
  const firstError = feed.error;
  const lastOffset = (aid: string) => ((pages[aid] ?? 1) - 1) * NOTIF_PAGE_SIZE;
  const fullCreators = feed.reads
    .filter((r) => r.offset === lastOffset(r.accountId) && (r.count ?? 0) >= NOTIF_PAGE_SIZE)
    .map((r) => r.accountId);
  const hasMore = pageable && !anyLoading && !firstError && fullCreators.length > 0;
  // Unverified: whether OnlyFans honours `offset`; the relay forwards it and keys its cache by it.
  const loadMore = () => setPages((prev) => {
    const next = { ...prev };
    for (const aid of fullCreators) next[aid] = (prev[aid] ?? 1) + 1;
    return next;
  });
  const showAccountTag = targetAccountIds.length > 1;
  const { marking, markAll, status: markStatus } = useMarkAllOfNotifsRead();
  const liveIds = targetAccountIds.filter((aid) => !activeAccounts.some((a) => a.id === aid && a.session_dead_at));
  const { ids: markIds, shown: markShown } = markAllControl(liveIds, activeAccounts);
  // Arrival badges clear only once every write landed; a failed one leaves them.
  const markAllRead = async () => {
    if (await markAll(markIds)) dispatchNotifCleared();
  };

  return (
    <div className="min-w-0">
      <InflowwPageHeader
        title="Notifications"
        onBack={back}
        actions={(
          <>
            {markShown && (
              <IfButton disabled={marking || markIds.length === 0} onClick={() => void markAllRead()}
                aria-label="Mark all read" className="max-sm:w-8 max-sm:px-0">
                <CheckCheck aria-hidden className="h-4 w-4 sm:hidden" />
                <span className="max-sm:hidden">Mark all read</span>
              </IfButton>
            )}
            {markStatus && <span role="status" className="text-xs text-err">{markStatus}</span>}
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              title="Notification settings"
              aria-label="Notification settings"
              className="grid h-5 w-5 place-items-center text-fg-dim hover:text-fg"
            >
              <Settings aria-hidden className="h-5 w-5" />
            </button>
          </>
        )}
      />
      <IfTabs aria-label="Notification types" tabs={TABS} value={filter.id} onChange={pick} />

      <IfBody>
        <section className="mx-auto max-w-[1000px]">
          <h2 className="mb-2.5 text-[14px] font-semibold text-fg">{[...platformNames].join(" and ") || copyPlatformName(sidebarPlatform)} notifications</h2>
          {targetAccountIds.length === 0 && accountsLoading ? (
            <FeedStatus loading error={undefined} empty={false} size="page" />
          ) : targetAccountIds.length === 0 ? (
            <NoFeedNote size="page" />
          ) : (
            <>
              {merged.length > 0 && (
                <div className="overflow-hidden rounded-[12px] bg-bg-elev-1">
                  {merged.map((m, i) => (
                    <NotificationRow
                      key={`${m.accountId}:${m.n.id ?? i}`}
                      size="page"
                      n={m.n}
                      accountId={m.accountId}
                      accountLabel={showAccountTag ? (accountLabel.get(m.accountId) ?? null) : null}
                      inboxGroup={fanInboxGroup((m.n.user || m.n.fromUser)?.id, splitConfigs.get(m.accountId))}
                    />
                  ))}
                </div>
              )}
              <FeedStatus
                size="page"
                loading={anyLoading}
                error={firstError}
                empty={merged.length === 0}
                onRetry={feed.refetch}
              />
              {hasMore && (
                <div className="my-4 text-center">
                  <IfButton onClick={loadMore}>Load more</IfButton>
                </div>
              )}
            </>
          )}
        </section>
      </IfBody>
      {settingsOpen && (
        <IfModal title="Notification settings" onClose={() => setSettingsOpen(false)} maskClosable>
          <NotifSettingsPane />
        </IfModal>
      )}
    </div>
  );
}
