"use client";

import { useCallback, useEffect, useReducer, useRef, useState, type ReactNode } from "react";
import { Bell } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";

import { useScope } from "@/contexts/ScopeContext";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { useOfNotifCount } from "@/hooks/useOfNotifCount";
import { usePopupDismiss, usePortalOwner } from "@/hooks/usePopupDismiss";
import { cn } from "@/lib/utils";
import { Bell01Line } from "@/components/shell/bellIcon";
import { HEADER_TILE, HEADER_TILE_ICON } from "@/components/shell/headerTile";
import type { FanTab } from "@/components/chat/useFanTabs";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { useLazyModule } from "@/lib/lazyModule";
import { bellPanelMod } from "@/components/shell/shellChunks";
import { applyCountEvent } from "@/lib/notifCounts";
import { scheduleStoreNotify } from "@/lib/frameNotify";
import {
  ALL_FILTER,
  NOTIF_ARRIVED_EVENT,
  NOTIF_CLEARED_EVENT,
  dispatchNotifCleared,
  readNotifFilterId,
  type FilterId,
  type NotifArrivedDetail,
} from "@/lib/notifSettings";
import {
  initBell, initPerTabBell, notificationBellReducer, OPEN_AGENCY_EVENT, type BellAction,
} from "./notificationBellReducer";

const TOPBAR_IDS: readonly FilterId[] = [
  ALL_FILTER, "subscribed", "purchases", "tip", "commented", "mentioned", "favorited", "message",
];
const PRO_IDS: readonly FilterId[] = ["subscribed", "tip", "purchases", ALL_FILTER];

export type OpenNotificationFan = (tab: FanTab) => "opened" | "exists" | "full" | null;

export interface NotificationBellClassNames {
  button: string;
  icon: string;
  badge: string;
  panel: string;
}

export interface BellAgencyTab {
  unread: number;
  panel?: ReactNode;
  settings?: ReactNode;
}

export type NotificationBellProps =
  | {
      variant?: "topbar";
      agency?: BellAgencyTab;
    }
  | {
      variant: "messages-pro";
      onOpenFan?: OpenNotificationFan;
      classNames: NotificationBellClassNames;
    };

export function NotificationBell(props: NotificationBellProps = {}) {
  const proProps = props.variant === "messages-pro" ? props : null;
  const pro = proProps !== null;
  const agency = props.variant === "messages-pro" ? undefined : props.agency;
  const [bell, dispatchNow] = useReducer(notificationBellReducer, pro,
    (p) => (p ? initPerTabBell(PRO_IDS) : initBell(readNotifFilterId("topbar"), TOPBAR_IDS)));
  if (!agency && bell.pane === "agency") dispatchNow({ type: "pane", pane: "of" });
  const queuedArrivals = useRef(0);
  const flushArrivals = useCallback(() => {
    for (; queuedArrivals.current > 0; queuedArrivals.current--) dispatchNow({ type: "arrived" });
  }, []);
  const dispatch = useCallback((action: BellAction) => {
    flushArrivals();
    dispatchNow(action);
  }, [flushArrivals]);
  const { open } = bell;
  const { accountId } = useScope();
  useEffect(() => { dispatch({ type: "scopeChanged" }); }, [accountId, dispatch]);
  const activeAccounts = useActiveAccounts();
  const qc = useQueryClient();
  const ref = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [panelMounted, setPanelMounted] = useState(false);
  useEffect(() => {
    if (open) setPanelMounted(true);
  }, [open]);
  const panelMod = useLazyModule(bellPanelMod, open || panelMounted);
  useEffect(() => enqueueIdleChunks([bellPanelMod], 3), []);

  const hasAgency = !!agency;
  useEffect(() => {
    if (!hasAgency) return;
    const onOpenAgency = () => dispatch({ type: "openAgency" });
    window.addEventListener(OPEN_AGENCY_EVENT, onOpenAgency);
    return () => window.removeEventListener(OPEN_AGENCY_EVENT, onOpenAgency);
  }, [hasAgency, dispatch]);

  useEffect(() => {
    const onArrived = (e: Event) => {
      const d = (e as CustomEvent<NotifArrivedDetail>).detail;
      if (accountId && d.accountId !== accountId) return;
      if (pro) {
        if (d.typeKey !== "message") applyCountEvent(qc, d.accountId, { kind: "arrived", key: d.typeKey });
        return;
      }
      queuedArrivals.current += 1;
      scheduleStoreNotify(flushArrivals);
    };
    const onCleared = () => {
      if (!pro) dispatch({ type: "cleared" });
    };
    window.addEventListener(NOTIF_ARRIVED_EVENT, onArrived);
    window.addEventListener(NOTIF_CLEARED_EVENT, onCleared);
    return () => {
      flushArrivals();
      window.removeEventListener(NOTIF_ARRIVED_EVENT, onArrived);
      window.removeEventListener(NOTIF_CLEARED_EVENT, onCleared);
    };
  }, [pro, accountId, qc, dispatch, flushArrivals]);

  const countAccountId = pro && !activeAccounts.some((a) => a.id === accountId && a.session_dead_at) ? accountId : null;
  const { count: scopedCount, counts, refetch: refetchCount } = useOfNotifCount(countAccountId);
  const proCount = pro && !accountId ? 0 : scopedCount;

  const openPanel = () => {
    dispatch({ type: "open", agencyUnread: agency?.unread ?? 0 });
    dispatchNotifCleared();
  };
  const closePanel = useCallback(() => {
    dispatch({ type: "close" });
    if (countAccountId) void refetchCount();
  }, [countAccountId, refetchCount, dispatch]);
  const togglePanel = () => (open ? closePanel() : openPanel());

  usePopupDismiss(ref, open, closePanel, {
    extraRefs: [panelRef],
    isInside: (t) => t instanceof Element && !!t.closest("[data-emoji-popover]"),
  });
  usePortalOwner(panelRef, ref, open && !pro);

  const total = bell.arrivals + (agency?.unread ?? 0);

  return (
    <div className={pro ? "flex flex-1" : "relative"} ref={ref}>
      {proProps ? (
        <button
          type="button"
          data-track="notif-bell"
          onClick={togglePanel}
          className={cn(proProps.classNames.button, "relative flex flex-1 items-center justify-center bg-[var(--inf-online,var(--color-ok))] text-white hover:opacity-90")}
        >
          <Bell aria-hidden className={proProps.classNames.icon} />
          Notifications{" "}
          {proCount > 0 && (
            <span className={cn(proProps.classNames.badge, "absolute grid place-items-center border-white/70 bg-[var(--inf-online,var(--color-ok))] text-white")}>{proCount}</span>
          )}
        </button>
      ) : (
        <button
          type="button"
          data-track="notif-bell"
          onClick={togglePanel}
          className={cn(HEADER_TILE, "px-2")}
          title="Notifications"
          aria-label="Notifications"
          aria-expanded={open}
        >
          <Bell01Line aria-hidden className={HEADER_TILE_ICON} />
          {total > 0 && (
            <span data-testid="bell-count" className="min-w-5 h-5 px-1.5 grid place-items-center rounded-full bg-pink text-white text-[12px] font-medium leading-none tabular-nums">
              {total > 99 ? "99+" : total}
            </span>
          )}
        </button>
      )}
      {(open || panelMounted) && panelMod && (
        <panelMod.NotificationBellPanel
          bell={bell}
          dispatch={dispatch}
          proProps={proProps}
          agency={agency}
          countAccountId={countAccountId}
          counts={counts}
          refetchCount={refetchCount}
          closePanel={closePanel}
          anchorRef={ref}
          panelRef={panelRef}
        />
      )}
    </div>
  );
}
