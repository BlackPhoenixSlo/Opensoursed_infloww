"use client";

import { useMemo } from "react";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";

import { useScope } from "@/contexts/ScopeContext";
import { rowCan, useAccountRows } from "@/hooks/useAccountRow";
import { useAccounts, useActiveAccounts } from "@/hooks/useAccounts";
import { useOfReadGate } from "@/hooks/useOfReadGate";
import { gateOptions, onScreenGate } from "@/lib/ofReadGate";
import { relay } from "@/lib/relay";
import { accountPlatform, canAccount, copyPlatformName, PLATFORM_NAME, useFallbackPlatform } from "@/lib/platform";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { cn } from "@/lib/utils";
import { EmptyState } from "@/components/ui/EmptyState";
import { FanOnlineDot } from "@/components/chat/OnlineDot";
import type { NotificationUser } from "@/lib/moneyRailStorage";
import { notificationHref, onNotificationClick } from "@/lib/notificationLink";
import {
  ALL_FILTER,
  dispatchNotifCleared,
  mapOfTypeToKey,
  type FilterId,
} from "@/lib/notifSettings";
import { Skeleton } from "@/components/ui/Skeleton";
import { NOTIF_PAGE_SIZE, fmtTime, notifPath, parseList, renderText, stripLeadingFanName } from "@/lib/notifText";

export type Filter = {
  id: FilterId;
  label: string;
  type: string | null;
};

export const FILTERS: Filter[] = [
  { id: ALL_FILTER,    label: "All",           type: null         },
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
  { id: ALL_FILTER,   label: "All",           type: null         },
];

export function useFeedName(accountIds: readonly string[], join?: string): string {
  const accounts = useActiveAccounts();
  const accountRow = useAccountRows();
  const fallback = useFallbackPlatform();
  const names = [...new Set(accountIds.map((id) => {
    const row = accountRow(id) ?? accounts.find((a) => a.id === id);
    return PLATFORM_NAME[row ? accountPlatform(row) : fallback];
  }))];
  if (names.length === 0) return copyPlatformName(fallback);
  return names.length > 1 && join === undefined ? "Fans" : names.join(join);
}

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
  const historyAccountIds = useMemo<string[]>(() => {
    const ids = accountId ? [accountId] : activeAccounts.map((a) => a.id);
    if (!gated) return ids;
    const dead = new Set(activeAccounts.filter((a) => a.session_dead_at).map((a) => a.id));
    return ids.filter((id) => !dead.has(id));
  }, [accountId, activeAccounts, gated]);
  const accountRow = useAccountRows();
  const accountIds = useMemo(() => historyAccountIds.filter((id) => {
    const row = accountRow(id) ?? activeAccounts.find((a) => a.id === id);
    return !row || rowCan(row, "notifications") !== false;
  }), [accountRow, activeAccounts, historyAccountIds]);
  const queryClient = useQueryClient();
  const gateOf = useOfReadGate(gated ? accountIds : NO_IDS, LIST_ROOTS);
  const targets = accountIds.flatMap((aid) =>
    Array.from({ length: Math.max(1, pages?.[aid] ?? 1) }, (_, i) => {
      const offset = i * NOTIF_PAGE_SIZE;
      const queryKey = offset === 0 ? ["notif-list", aid, type] : ["notif-list", aid, type, offset];
      return { aid, offset, queryKey };
    }));

  const load = async (aid: string, offset: number, bypass: boolean) => {
    const path = notifPath(type, offset);
    return parseList(await relay.get(bypass ? path + "&refresh=1" : path, { accountId: aid }));
  };

  const queries = useQueries({
    queries: targets.map(({ aid, offset, queryKey }) => ({
      queryKey,
      queryFn: () => load(aid, offset, false),
      enabled,
      staleTime: 30_000,
      refetchOnWindowFocus: false,
      ...(gated ? gateOptions(onScreenGate(gateOf(aid))) : {}),
    })),
  });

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

  const fetching = queries.some((q) => q.isFetching);
  return {
    accountIds,
    historyAccountIds,
    fetching,
    rows,
    reads,
    loading: enabled && queries.some((q) => q.isLoading),
    error: queries.find((q) => q.error)?.error as Error | undefined,
    refetch: () => { for (const q of queries) if (q.error) void q.refetch(); },
    refresh: () => {
      if (targets.length === 0 || targets.some(({ queryKey }) => queryClient.getQueryState(queryKey)?.fetchStatus === "fetching")) return false;
      for (const { aid, offset, queryKey } of targets) {
        void queryClient.fetchQuery({
          queryKey,
          queryFn: () => load(aid, offset, true),
          staleTime: 0,
          retry: false,
        }).catch(() => undefined);
      }
      return true;
    },
  };
}

export type NotifSize = "bell" | "page";

const NO_SESSIONS = "No active sessions. Capture one in Manage creators to see notifications.";

export function NoFeedNote({ size = "bell" }: { size?: NotifSize }) {
  const { accountId } = useScope();
  const liveCreators = useActiveAccounts().filter((account) => !account.session_dead_at && (!accountId || account.id === accountId));
  const accountsLoading = useAccounts().isLoading;
  const unsupported = liveCreators.length > 0 && liveCreators.every((creator) => !canAccount(creator, "notifications"));
  let text = NO_SESSIONS;
  if (unsupported) {
    const platforms = new Set(liveCreators.map(accountPlatform));
    const platform = accountPlatform(liveCreators[0]);
    text = platforms.size === 1 ? `${PLATFORM_NAME[platform]} has no notifications feed.` : "These Creators have no notifications feed.";
  }
  if (accountsLoading) return <FeedStatus loading error={undefined} empty={false} size={size} />;
  if (size === "page") {
    return (
      <EmptyState
        className="py-16"
        text={text}
        action={unsupported ? undefined : <Link href="/creators" className="text-[14px] text-accent hover:text-accent-hover">Manage creators</Link>}
      />
    );
  }
  return <div className="p-4 text-xs text-fg-dim">{text}</div>;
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

export function Row({
  n, accountId, accountLabel, inboxGroup, size = "bell",
}: {
  n: NotificationItem;
  accountId: string;
  accountLabel: string | null;
  inboxGroup?: number | null;
  size?: NotifSize;
}) {
  const user = n.user || n.fromUser || {};
  const page = size === "page";
  const avatar = proxyImage(user.avatar ?? null, accountId, null, thumbWidth(page ? 36 : 28), "cover");
  const rawText = renderText(n.text || n.description || "", n.replacePairs, "");
  const text = stripLeadingFanName(rawText, user.name);
  const href = notificationHref(accountId, user);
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
          {inboxGroup != null && (
            <>
              <span>·</span>
              <span
                data-inbox-group={inboxGroup}
                title={`Split Inbox: Inbox ${inboxGroup}`}
                className={page
                  ? "rounded-[4px] bg-bg-elev-2 px-1.5 text-[11px] font-medium text-fg-dim tabular-nums"
                  : "px-1 rounded bg-bg-elev-1 border border-border tabular-nums"}
              >
                Inbox {inboxGroup}
              </span>
            </>
          )}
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
  const responded = mapOfTypeToKey(n.type) === "message" && typeof n.respondedBy === "string" ? n.respondedBy : null;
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
