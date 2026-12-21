"use client";

import { useQuery } from "@tanstack/react-query";

import { FanslyPosts } from "@/components/fansly-manager/FanslyPosts";
import { FanvueAvatar } from "@/components/fanvue-manager/FanvueAvatar";
import { EmptyState, IfBody, IfCard } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import { fmtInt } from "@/lib/format";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { ofMeQuery } from "@/lib/ofMe";

export function FanslyProfile({ accountId }: { accountId: string }) {
  const q = useQuery(ofMeQuery(accountId));
  const me = q.data;
  const counts: [string, number | null | undefined][] = [
    ["Followers", me?.followersCount],
    ["Photos", me?.photosCount],
    ["Videos", me?.videosCount],
  ];

  return (
    <IfBody className="space-y-4">
      <IfCard className="max-w-3xl">
        {q.isError ? (
          <EmptyState kind="error" size="sm" text="Could not load the profile." onRetry={() => void q.refetch()} />
        ) : !me ? (
          <div className="space-y-3">
            <Skeleton className="h-28 w-full" />
            <Skeleton className="h-4 w-40" />
            <Skeleton className="h-3 w-24" />
          </div>
        ) : (
          <div className="min-w-0">
            {me.header ? (
              <img src={proxyImage(me.header, accountId, null, thumbWidth(780))} alt="" className="h-28 w-full rounded-[8px] object-cover sm:h-40" />
            ) : (
              <div className="h-28 w-full rounded-[8px] bg-bg-elev-2 sm:h-40" />
            )}
            <div className="mt-3 flex min-w-0 items-center gap-3">
              <FanvueAvatar
                src={proxyImage(me.avatar, accountId, null, thumbWidth(64), "cover")}
                name={me.name || me.username || ""}
                className="size-16"
              />
              <div className="min-w-0">
                <h2 className="truncate text-[18px] font-medium text-fg">{me.name || "—"}</h2>
                {me.username && <p className="truncate text-[13px] text-muted">@{me.username}</p>}
              </div>
            </div>
            {me.about && <p className="mt-3 whitespace-pre-line break-words text-[14px] text-fg">{me.about}</p>}
            <dl className="mt-4 flex flex-wrap gap-x-6 gap-y-2">
              {counts.map(([label, n]) => (
                <div key={label}>
                  <dt className="text-[12px] text-muted">{label}</dt>
                  <dd className="text-[16px] font-medium text-fg tabular-nums">{fmtInt(n)}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      </IfCard>
      <FanslyPosts accountId={accountId} />
    </IfBody>
  );
}
