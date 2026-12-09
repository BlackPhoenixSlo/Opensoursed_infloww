"use client";

import type { FanvueNotification } from "@/lib/fanvueReads";

const when = (iso?: string) =>
  iso ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";

const ACTIONS: Record<string, string> = {
  tip: "sent a tip", subscribed: "subscribed", purchases: "made a purchase", commented: "commented", favorited: "liked a post",
};
export const noticeLine = (n: FanvueNotification) =>
  `${n.user?.name ?? n.user?.username ?? "A fan"} ${ACTIONS[n.type ?? ""] ?? "sent a notification"}`;

export function NoticeRows({ list }: { list: FanvueNotification[] }) {
  return (
    <ul className="mt-3 divide-y divide-border">
      {list.map((n, i) => (
        <li key={`${n.createdAt ?? ""}-${i}`} className="flex items-start gap-3 py-2.5">
          <span aria-label={n.isRead ? undefined : "Unread"}
            className={n.isRead ? "mt-1.5 size-2 shrink-0" : "mt-1.5 size-2 shrink-0 rounded-full bg-accent"} />
          <p className="min-w-0 flex-1 text-[14px] text-fg">{noticeLine(n)}</p>
          <time dateTime={n.createdAt} className="shrink-0 text-[12px] text-fg-dim">{when(n.createdAt)}</time>
        </li>
      ))}
    </ul>
  );
}
