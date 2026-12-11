"use client";


import { useOnlineFanMembership } from "@/hooks/useOnlineSubscribers";
import type { FanId } from "@/lib/fanId";
import { ONLINE_DOT_CLASS } from "@/lib/onlineDotClass";
import type { OFChatItem } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { isFanOnline, type Seen } from "./isFanOnline";

export function useFanOnline(
  accountId: string | null | undefined,
  fanId: FanId | null | undefined,
  row?: OFChatItem,
  profile?: Seen,
): boolean {
  const onRoster = useOnlineFanMembership(accountId ?? null, fanId == null ? null : String(fanId));
  return isFanOnline(row, profile, onRoster);
}

export const ONLINE_DOT_TOP_RIGHT = "top-0 bottom-auto";

type Placement = "avatar" | "inline";

export function OnlineDot({ online, className, placement = "avatar" }: {
  online: boolean;
  className?: string;
  placement?: Placement;
}) {
  const label = online ? "Online" : "Offline";
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      className={cn(
        placement === "avatar" && cn(ONLINE_DOT_CLASS, "absolute border-[var(--inf-pane,var(--color-panel))]"),
        className,
        online ? "bg-[var(--inf-online,var(--color-ok))]" : "bg-[var(--inf-offline,var(--color-fg-dim))]",
      )}
    />
  );
}

export function FanOnlineDot({ accountId, fanId, row, profile, className, placement }: {
  accountId: string | null | undefined;
  fanId: FanId | null | undefined;
  row?: OFChatItem;
  profile?: Seen;
  className?: string;
  placement?: Placement;
}) {
  return <OnlineDot online={useFanOnline(accountId, fanId, row, profile)} className={className} placement={placement} />;
}
