"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { IfCard, IfSegmented } from "@/components/ui/infloww";
import type { IfOption } from "@/components/ui/ifSelect";
import { fanvueQuery, refusalOf, toCents, useFanvueReads } from "@/lib/fanvueReads";
import { fmtPrice } from "@/lib/format";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { useManagerControl } from "@/lib/useManagerControl";

import { FanvueAvatar } from "./FanvueAvatar";
import { useFanvueCreator } from "./fanvueCreator";
import { SyncPaused } from "./FanvueEarnings";
import { FullAiCard } from "./FanvueFullAi";
import { NoticeRows } from "./FanvueNoticeRows";
import { defaultRange, localDay } from "./fanvueDays";
import { ReadFrame } from "./ReadFrame";

type Period = "7" | "30";
const PERIODS: IfOption<Period>[] = [{ value: "7", label: "7 days" }, { value: "30", label: "30 days" }];

export function periodRange(days: number, now = new Date()): { startDate: string; endDate: string } {
  const { from, to } = defaultRange(localDay(now), days);
  return { startDate: from, endDate: to };
}

export function FanvueHome() {
  return (
    <div className="grid grid-cols-1 gap-4 p-4 lg:grid-cols-2 lg:p-6">
      <ProfileCard />
      <EarningsCard />
      <NotificationsCard />
      <FullAiCard />
    </div>
  );
}

function ProfileCard() {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const q = useQuery(fanvueQuery(reads, accountId, "me"));
  return (
    <IfCard title="Profile">
      <ReadFrame query={q} isEmpty={(me) => !me.name && !me.username} empty="No profile details yet." failed="Couldn't load the profile.">
        {(me) => (
          <div className="mt-4 flex min-w-0 items-center gap-3">
            <FanvueAvatar src={proxyImage(me.avatar, accountId, null, thumbWidth(48), "cover")} name={me.name ?? me.username ?? ""} className="size-12 text-[14px]" />
            <div className="min-w-0">
              {me.name && <p className="truncate text-[16px] font-medium text-fg">{me.name}</p>}
              {me.username && <p className="truncate text-[14px] text-fg-dim">@{me.username}</p>}
            </div>
          </div>
        )}
      </ReadFrame>
    </IfCard>
  );
}

function EarningsCard() {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const [period, setPeriod] = useState<Period>("7");
  const q = useQuery(fanvueQuery(reads, accountId, "payoutStats", periodRange(Number(period))));
  const control = useManagerControl("/home#period", { refusal: refusalOf(q.error) });
  return (
    <IfCard title="Earnings" extra={control && (
      <div className="relative" {...control.props}>
        <IfSegmented aria-label="Earnings period" options={PERIODS} value={period} onChange={control.greyed ? () => {} : setPeriod} />
        {control.note}
      </div>
    )}>
      <SyncPaused className="mt-2" />
      <ReadFrame query={q} isEmpty={(d) => !d.list?.total?.all} empty="No earnings in this period." failed="Couldn't load earnings.">
        {(d) => (
          <div className="mt-4">
            <p className="text-[28px] font-semibold text-fg">{fmtPrice(toCents(d.list.total?.all?.total_net))}</p>
            <p className="text-[12px] text-fg-dim">Net, last {period} days</p>
          </div>
        )}
      </ReadFrame>
    </IfCard>
  );
}

function NotificationsCard() {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const q = useQuery(fanvueQuery(reads, accountId, "notifications", { limit: 5, include_counts: 1 }));
  const feedCounts = q.isSuccess ? q.data?.counts : undefined;
  const count = useQuery({
    ...fanvueQuery(reads, accountId, "notificationCount"),
    enabled: !!accountId && q.isSuccess && !feedCounts,
  });
  const badge = useManagerControl("/home#unread", { refusal: refusalOf(feedCounts ? null : q.error ?? count.error) });
  const unread = feedCounts ? feedCounts.all : q.isError || count.error ? undefined : count.data?.all;
  return (
    <IfCard title="Notifications" className="lg:col-span-2" extra={badge && (badge.greyed ? (
      <span className="relative inline-flex">
        <span aria-label="Unread notifications" tabIndex={0} className="rounded-full bg-bg-elev-2 px-2 text-[12px] text-fg-dim opacity-60" {...badge.props}>–</span>
        {badge.note}
      </span>
    ) : typeof unread === "number" && (
      <span aria-label="Unread notifications" className="rounded-full bg-bg-elev-2 px-2 text-[12px] text-fg" {...badge.props}>{unread}</span>
    ))}>
      <ReadFrame query={q} isEmpty={(d) => d.list.length === 0} empty="No notifications yet." failed="Couldn't load notifications.">
        {(d) => <NoticeRows list={d.list} />}
      </ReadFrame>
    </IfCard>
  );
}
