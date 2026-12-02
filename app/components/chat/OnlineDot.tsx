"use client";


import { useIsOnOnlineList } from "@/hooks/useOnlineSubscribers";
import type { FanId } from "@/lib/fanId";
import { MP } from "@/lib/messagesPro";
import type { OFChatItem } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { isFanOnline, type Seen } from "./isFanOnline";

export function useFanOnline(
  accountId: string | null | undefined,
  fanId: FanId | null | undefined,
  row?: OFChatItem,
  profile?: Seen,
): boolean {
  const listed = useIsOnOnlineList(accountId ?? null, fanId);
  return listed || isFanOnline(row, profile);
}

export const ONLINE_DOT_TOP_RIGHT = "absolute top-0 right-0 size-2.5 rounded-full border border-[var(--inf-pane,var(--color-panel))]";

export function OnlineDot({ online, className }: { online: boolean; className?: string }) {
  const label = online ? "Online" : "Offline";
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      className={cn(
        className ?? cn(MP.fanList.onlineDot, "absolute border-[var(--inf-pane,var(--color-panel))]"),
        online ? "bg-[var(--inf-online,var(--color-ok))]" : "bg-[var(--inf-offline,var(--color-fg-dim))]",
      )}
    />
  );
}

export function FanOnlineDot({ accountId, fanId, row, profile, className }: {
  accountId: string | null | undefined;
  fanId: FanId | null | undefined;
  row?: OFChatItem;
  profile?: Seen;
  className?: string;
}) {
  return <OnlineDot online={useFanOnline(accountId, fanId, row, profile)} className={className} />;
}
