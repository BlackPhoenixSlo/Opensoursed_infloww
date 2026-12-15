"use client";


import { useMemo } from "react";
import { Loader2, MessageCircle, RefreshCw } from "lucide-react";

import { useAccountLabelMap } from "@/components/NotificationFeed";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { useFanSpend } from "@/hooks/useFanSpend";
import { useOFUserNameMap } from "@/hooks/useOFUser";
import { onlineDotFreshUntil, useOnlineRosters, useWakeAt, type OnlineFan } from "@/hooks/useOnlineSubscribers";
import { useSplitInboxConfigs } from "@/hooks/useSplitInbox";
import { fanIdFromParam, type FanId } from "@/lib/fanId";
import { fanName } from "@/lib/fanName";
import { fmtPrice } from "@/lib/format";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { MP } from "@/lib/messagesPro";
import type { OFChatItem } from "@/lib/relay";
import { fanInboxGroup } from "@/lib/splitInbox";
import { cn } from "@/lib/utils";
import { OnlineDot } from "./OnlineDot";
import { onlineFansPanelStatus } from "./onlineFansPanelStatus";
import type { FanTab } from "./useFanTabs";

interface PanelRow {
  accountId: string;
  fan: OnlineFan;
  fanId: FanId;
  name: string;
  onlineUntil: number;
}

export function OnlineFansPanel({ accountIds, showCreator, onOpenFan, onMessageAll, className }: {
  accountIds: readonly string[];
  showCreator: boolean;
  onOpenFan: (tab: FanTab) => void;
  onMessageAll?: () => void;
  className?: string;
}) {
  const now = Date.now();
  const rosters = useOnlineRosters(accountIds, now);
  const names = useOFUserNameMap();
  const labels = useAccountLabelMap(useActiveAccounts());

  const rows = useMemo<PanelRow[]>(() => rosters.flatMap(({ accountId, roster }) => roster?.fans.map((fan) => ({
    accountId,
    onlineUntil: onlineDotFreshUntil(roster.writtenAt),
    fan,
    fanId: fanIdFromParam(fan.id) ?? fan.id,
    name: fanName([names.get(`${accountId}:${fanIdFromParam(fan.id) ?? fan.id}`), fan], fan.id),
  })) ?? []), [rosters, names]);
  const spendRows = useMemo(
    () => rows.map((r): OFChatItem => ({ withUser: { id: r.fanId }, __accountId: r.accountId, hasUnread: false })),
    [rows],
  );
  const { spend, loaded: spendLoaded } = useFanSpend(spendRows);
  const splitAccountIds = useMemo(() => [...new Set(rows.map((r) => r.accountId))].sort(), [rows]);
  const splitConfigs = useSplitInboxConfigs(splitAccountIds);

  const { fetching, loading, message, updated, countLabel, nextChangeAt } = onlineFansPanelStatus(rosters, rows.length, now);
  useWakeAt(nextChangeAt);
  const refresh = () => { for (const r of rosters) void r.refetch(); };

  return (
    <div
      role="dialog"
      aria-label="Online fans"
      className={cn(className, "absolute bg-panel border border-border rounded-lg shadow-xl z-40 flex flex-col")}
    >
      <div className="flex items-center gap-2 border-b border-border px-3 py-2">
        <h3 className="text-sm font-semibold text-fg">Online fans</h3>
        {countLabel !== null && <span className="text-xs tabular-nums text-fg-dim">{countLabel}</span>}
        {updated && <span className="text-xs text-fg-dim">{updated}</span>}
        {fetching && rows.length > 0 && (
          <span role="status" aria-label="Refreshing" className="flex gap-0.5">
            {[0, 1, 2].map((i) => (
              <span key={i} className="size-1 rounded-full bg-fg-dim animate-pulse motion-reduce:animate-none" style={{ animationDelay: `${i * 150}ms` }} />
            ))}
          </span>
        )}
        <button
          type="button"
          onClick={refresh}
          disabled={fetching || rosters.length === 0}
          aria-label="Refresh online fans"
          title="Refresh"
          className="ml-auto grid place-items-center size-9 md:size-7 rounded-md text-fg-dim hover:text-fg hover:bg-bg-elev-1 disabled:opacity-50"
        >
          <RefreshCw aria-hidden className="size-4" />
        </button>
      </div>
      {onMessageAll && (
        <div className="flex justify-end border-b border-border px-3 py-2">
          <button
            type="button"
            onClick={onMessageAll}
            className="h-9 md:h-7 px-3 rounded-md bg-accent text-white text-xs font-medium hover:bg-accent-hover"
          >
            Message all online fans
          </button>
        </div>
      )}
      <div className="flex-1 min-h-0 overflow-y-auto">
        {loading && (
          <div role="status" aria-label="Loading online fans" className="grid place-items-center py-10">
            <Loader2 aria-hidden className="size-5 animate-spin text-accent" />
          </div>
        )}
        {message && <p className="px-3 py-6 text-center text-xs text-fg-dim">{message}</p>}
        {rows.map((r) => {
          const tab = { accountId: r.accountId, fanId: r.fanId, name: r.name };
          const cents = spend.get(`${r.accountId}:${r.fanId}`)?.spend_cents ?? (spendLoaded ? 0 : null);
          const avatar = proxyImage(r.fan.avatar ?? null, r.accountId, null, thumbWidth(40), "cover");
          const inboxGroup = fanInboxGroup(r.fanId, splitConfigs.get(r.accountId));
          return (
            <div key={`${r.accountId}:${r.fan.id}`} className="flex items-center gap-2.5 px-3 py-2 hover:bg-bg-elev-1/40">
              <button
                type="button"
                onClick={() => onOpenFan(tab)}
                className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
              >
                <span aria-hidden className="relative shrink-0">
                  <span className="size-8 rounded-full overflow-hidden grid place-items-center bg-bg-elev-2 text-xs text-fg">
                    {avatar
                      ? <img src={avatar} alt="" loading="lazy" decoding="async" className="w-full h-full object-cover" />
                      : r.name.trim().slice(0, 2).toUpperCase()}
                  </span>
                  <OnlineDot online={now < r.onlineUntil} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5 min-w-0">
                    <span className="truncate text-sm text-fg">{r.name}</span>
                    {inboxGroup != null && (
                      <span
                        data-inbox-group={inboxGroup}
                        title={`Split Inbox: Inbox ${inboxGroup}`}
                        className={cn(MP.ours.OnlineFansPanel.inboxTag, "shrink-0 whitespace-nowrap bg-bg-elev-2 text-fg-dim")}
                      >
                        Inbox {inboxGroup}
                      </span>
                    )}
                  </span>
                  {showCreator && (
                    <span className="block truncate text-xs text-fg-dim">{labels.get(r.accountId) ?? r.accountId}</span>
                  )}
                </span>
                <span className="shrink-0 text-xs tabular-nums text-fg-dim">{cents === null ? "" : fmtPrice(cents)}</span>
              </button>
              <button
                type="button"
                onClick={() => onOpenFan(tab)}
                aria-label={`Open chat with ${r.name}`}
                title="Open chat"
                className="grid place-items-center shrink-0 size-9 md:size-7 rounded-md text-fg-dim hover:text-fg hover:bg-bg-elev-1"
              >
                <MessageCircle aria-hidden className="size-4" />
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
