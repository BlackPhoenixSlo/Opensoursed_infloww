"use client";

import { useQueries, useQuery } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useReducer } from "react";

import { IfButton, IfTabs } from "@/components/ui/infloww";
import type { IfOption } from "@/components/ui/ifSelect";
import { withCreator } from "@/lib/creatorHref";
import { FANVUE_BASE, NOTIFICATION_TYPES, isNotificationType, type NotificationType } from "@/lib/fanvueManagerRoute";
import { fanvueQuery, refusalOf, useFanvueReads, type NotificationsResp } from "@/lib/fanvueReads";
import type { ControlId } from "@/lib/fanvueControls";
import { useManagerControl } from "@/lib/useManagerControl";

import { ControlButton } from "./ControlButton";
import { useFanvueCreator } from "./fanvueCreator";
import { fanvueListView, mergeFrames } from "./fanvueListView";
import { NoticeRows } from "./FanvueNoticeRows";
import {
  NOTIFICATION_TABS, PAYOUTS_LACK, buildNotificationsQuery, isReadable, notificationsInitial, notificationsMore, unreadOf,
  type NotificationsView,
} from "./notificationsView";
import { ReadFrame } from "./ReadFrame";

export function FanvueNotifications() {
  const last = (usePathname() ?? "").split("/").pop() ?? "";
  return isNotificationType(last) ? <NotificationsBody key={last} tab={last} /> : null;
}

function LackedSection({ id }: { id: ControlId }) {
  const c = useManagerControl(id);
  return c && (
    <section aria-label="Notifications" className="relative rounded-[12px] bg-bg-elev-1 px-6 py-4 max-lg:px-4" {...c.props}>
      <p className="text-[14px] text-fg-dim">{c.text}</p>
      {c.note}
    </section>
  );
}

function NotificationsBody({ tab }: { tab: NotificationType }) {
  const router = useRouter();
  const creator = useSearchParams()?.get("creator") ?? null;
  const [view, dispatch] = useReducer(fanvueListView<NotificationsView>, tab, notificationsInitial);
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const query = buildNotificationsQuery(view);
  const pages = useQueries({ queries: (query ?? []).map((p, i) =>
    fanvueQuery(reads, accountId, "notifications", i === 0 ? { ...p, include_counts: 1 } : p)) });
  const first = pages[0];
  const feedCounts = first?.data?.counts;
  const counts = useQuery({
    ...fanvueQuery(reads, accountId, "notificationCount"),
    enabled: !!accountId && (!first || (!first.isPending && !feedCounts)),
  });
  const frame = mergeFrames<NotificationsResp>(pages);
  const refusal = refusalOf(frame.error);
  const tabs = useManagerControl("/notifications/{type}#tabs", { refusal });
  const feed = useManagerControl("/notifications/{type}#list", { refusal });
  const lacked = useManagerControl(PAYOUTS_LACK);
  const unread = useManagerControl("/notifications/{type}#unread", { refusal: refusalOf(feedCounts ? null : counts.error) });
  const shown = NOTIFICATION_TABS[tab];
  const more = !!pages.at(-1)?.data?.hasMore && !frame.isFetching;
  const counted = unread && !unread.greyed ? feedCounts ?? (counts.error ? undefined : counts.data) : undefined;
  const options: IfOption<NotificationType>[] = NOTIFICATION_TYPES.map((t) => {
    const spec = NOTIFICATION_TABS[t];
    const { label } = spec;
    if ("lacks" in spec) {
      return { value: t, title: lacked?.text ?? undefined, label: lacked ? <span className="text-fg-dim opacity-60" {...lacked.props}>{label}</span> : label };
    }
    const n = unreadOf(counted, t);
    return {
      value: t,
      label: (
        <>
          {label}
          {unread && n > 0 && (
            <span aria-label={`${n} unread`} className="ml-1.5 rounded-full bg-bg-elev-2 px-1.5 text-[12px] text-fg-dim" {...unread.props}>{n}</span>
          )}
        </>
      ),
    };
  });
  const unreadGreyed = unread?.greyed && (
    <span className="relative inline-flex">
      <span aria-label="Unread notifications" tabIndex={0} className="rounded-full bg-bg-elev-2 px-2 text-[12px] text-fg-dim opacity-60" {...unread.props}>–</span>
      {unread.note}
    </span>
  );
  return (
    <div className="flex flex-col">
      {tabs && (
        <div className="relative" {...tabs.props}>
          <IfTabs aria-label="Notification types" tabs={options} value={tab} wrap className="max-lg:px-4" extra={unreadGreyed}
            onChange={(t) => !tabs.greyed && isReadable(t) && t !== tab && router.push(withCreator(`${FANVUE_BASE}/notifications/${t}`, creator))} />
          {tabs.note}
          {lacked?.note}
        </div>
      )}
      <div className="flex flex-col gap-3 p-4 lg:p-6">
        <ControlButton id="/notifications/{type}#mark-read" className="self-end">Mark all as read</ControlButton>
        {"lacks" in shown ? <LackedSection id={shown.lacks} /> : feed && (
          <section aria-label="Notifications" className="relative flex flex-col gap-3 rounded-[12px] bg-bg-elev-1 px-6 pb-4 pt-2 max-lg:px-4" {...feed.props}>
            <ReadFrame query={frame} isEmpty={(d) => d.every((p) => p.list.length === 0)} empty="No notifications here yet." failed="Couldn't load notifications.">
              {(d) => <NoticeRows list={d.flatMap((p) => p.list)} />}
            </ReadFrame>
            {more && (
              <IfButton className="self-center" onClick={() => dispatch(notificationsMore(pages.length))} {...feed.props}>
                Load more
              </IfButton>
            )}
            {feed.note}
          </section>
        )}
      </div>
    </div>
  );
}
