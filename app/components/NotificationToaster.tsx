"use client";


import { memo, useEffect, useMemo } from "react";
import { useQueries, useQueryClient } from "@tanstack/react-query";

import { ErrorBoundary } from "@/components/ErrorBoundary";
import { moreLabel } from "@/components/chat/msgNotif";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { useAccessChangeNotices } from "@/hooks/useAccessChangeNotices";
import { useInboxRealtime } from "@/hooks/useInboxRealtime";
import { ofProfileQuery, ownAvatar, pickAvatarUrl, type AccountAvatar } from "@/hooks/useAccountAvatar";
import { splitInboxQueryOptions, type SplitInboxConfig, type SplitInboxResponse } from "@/lib/splitInbox";
import { chatTogglesInSettings } from "@/lib/chatToggles";
import { lazyModule, useLazyModuleState } from "@/lib/lazyModule";
import { proxyImage } from "@/lib/mediaUrl";
import { onNotice } from "@/lib/notices";
import { onNotificationClick } from "@/lib/notificationLink";
import { actionText, labelFor } from "@/lib/notifText";
import { dispatchNotifCleared } from "@/lib/notifSettings";
import { fanInboxGroup } from "@/lib/splitInbox";
import {
  TOAST_TTL_MS,
  dismissToast,
  nameLateToasts,
  pushToast,
  useToastStack,
  type Toast,
} from "./toastStore";
import { useNotificationDelta } from "./useNotificationDelta";

function NotificationDeltaPoller() {
  useNotificationDelta();
  return null;
}

function InboxRealtimeListener() {
  useInboxRealtime();
  return null;
}

const ToastCard = memo(function ToastCard({
  t,
  splitConfig,
  creatorProfile,
}: {
  t: Toast;
  splitConfig: SplitInboxConfig | null;
  creatorProfile: AccountAvatar | null | undefined;
}) {
  const inboxGroup = fanInboxGroup(t.user?.id, splitConfig);
  const creatorAvatar = proxyImage(pickAvatarUrl(creatorProfile), t.accountId, null, 64);
  const creator = t.msgNotif ? moreLabel(t.msgNotif.creator, t.msgNotif.more) : creatorProfile?.name || null;
  const ring = t.bubble ? "ring-1 ring-accent shadow-xl" : "ring-1 ring-border shadow-lg";
  const body = (
    <div
      className={
        "group relative pointer-events-auto w-auto sm:w-[340px] bg-bg-elev-1 rounded-xl overflow-hidden px-4 pt-3 pb-2.5 " +
        ring
      }
      data-testid={t.msgNotif ? "msg-notif-toast" : "notif-toast"}
      title={t.msgNotif ? (chatTogglesInSettings() ? "Turn off in Settings → Preferences" : "Turn off with PopNotif (top right)") : undefined}
    >
      <div className="min-w-0 pr-8">
        <div className="text-[15px] leading-snug truncate">
          {t.user?.name && <span className="font-medium text-fg">{t.user.name}</span>}
          {t.user?.username && <span className="text-fg-dim"> @{t.user.username}</span>}
        </div>
        <div className="text-[14px] text-fg-dim leading-snug mt-0.5 line-clamp-3">
          {t.user?.name || t.user?.username ? actionText(t.text, t.user) : t.text}
        </div>
      </div>
      <div className="mt-2.5 pt-2 border-t border-border/70 flex items-center gap-2 text-[13px] text-fg-dim min-w-0">
        {creatorAvatar && (
          <img src={creatorAvatar} alt="" loading="lazy" decoding="async" className="w-5 h-5 rounded object-cover shrink-0" />
        )}
        <span className="truncate">{creator ?? labelFor(t.typeKey, t.rawType)}</span>
        {inboxGroup != null && (
          <span
            data-inbox-group={inboxGroup}
            title={`Split Inbox: Inbox ${inboxGroup}`}
            className="shrink-0 px-1 rounded border border-border tabular-nums text-[11px]"
          >
            Inbox {inboxGroup}
          </span>
        )}
        {t.action && (
          <button
            type="button"
            onClick={(e) => { e.preventDefault(); e.stopPropagation(); t.action?.run(); dismissToast(t.accountId, t.id); }}
            className="ml-auto text-[11px] px-2 h-10 sm:h-6 rounded border border-border hover:bg-panel shrink-0 text-fg"
          >
            {t.action.label}
          </button>
        )}
      </div>
      <button
        type="button"
        onClick={(e) => { e.preventDefault(); e.stopPropagation(); dismissToast(t.accountId, t.id); }}
        className="absolute top-2.5 right-2.5 text-accent hover:brightness-125 w-10 h-10 sm:w-7 sm:h-7 grid place-items-center rounded-full"
        aria-label="Dismiss"
      >
        <svg viewBox="0 0 28 28" className="w-7 h-7" aria-hidden="true">
          <circle cx="14" cy="14" r="12" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="2" />
          <circle
            data-testid="toast-countdown"
            cx="14" cy="14" r="12" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"
            pathLength={100} strokeDasharray="100" transform="rotate(-90 14 14)"
            className="animate-toast-countdown"
            style={{ animationDuration: `${TOAST_TTL_MS}ms`, animationDelay: `${Math.min(0, t.expiresAt - Date.now() - TOAST_TTL_MS)}ms` }}
          />
          <path d="M10 10l8 8M18 10l-8 8" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
      </button>
    </div>
  );
  if (t.href) {
    const href = t.href;
    return (
      <a
        href={href}
        className="block animate-toast-in"
        onClick={(e) => {
          onNotificationClick(e, href);
          if (!t.pop) dispatchNotifCleared();
          dismissToast(t.accountId, t.id);
        }}
      >
        {body}
      </a>
    );
  }
  return <div className="animate-toast-in">{body}</div>;
});

const profileStaleByAccount = new Map<string, (query: { state: { data?: AccountAvatar | null } }) => number>();
const profileSelectByAccount = new Map<string, (profile: AccountAvatar | null) => AccountAvatar | null>();

function profileStaleFor(id: string) {
  let fn = profileStaleByAccount.get(id);
  if (!fn) {
    fn = (query) => (query.state.data && !ownAvatar(query.state.data, id) ? 0 : Infinity);
    profileStaleByAccount.set(id, fn);
  }
  return fn;
}

function profileSelectFor(id: string) {
  let fn = profileSelectByAccount.get(id);
  if (!fn) {
    fn = (profile) => ownAvatar(profile, id);
    profileSelectByAccount.set(id, fn);
  }
  return fn;
}

function ToastStack() {
  const toasts = useToastStack();
  const qc = useQueryClient();
  useEffect(() => nameLateToasts(qc), [qc]);
  const accountIdsKey = useMemo(
    () => [...new Set(toasts.map((t) => t.accountId).filter((id): id is string => !!id))].sort().join("\0"),
    [toasts],
  );
  const accountIds = useMemo(() => (accountIdsKey ? accountIdsKey.split("\0") : []), [accountIdsKey]);
  const splitQueryDefs = useMemo(
    () => accountIds.map((id) => ({ ...splitInboxQueryOptions(id), enabled: false })),
    [accountIds],
  );
  const profileQueryDefs = useMemo(
    () => accountIds.map((id) => ({
      ...ofProfileQuery(id),
      enabled: false,
      staleTime: profileStaleFor(id),
      select: profileSelectFor(id),
    })),
    [accountIds],
  );
  const splitQueries = useQueries({ queries: splitQueryDefs });
  const profileQueries = useQueries({ queries: profileQueryDefs });
  if (toasts.length === 0) return null;
  const splitByAccount = new Map<string, SplitInboxConfig | null>();
  const profileByAccount = new Map<string, AccountAvatar | null | undefined>();
  accountIds.forEach((id, i) => {
    const cfg = (splitQueries[i]?.data as SplitInboxResponse | undefined)?.config;
    splitByAccount.set(id, cfg && typeof cfg.group_count === "number" ? cfg : null);
    profileByAccount.set(id, profileQueries[i]?.data);
  });
  const lanes = [
    { key: "bell", list: toasts.filter((t) => !t.pop) },
    { key: "pop", list: toasts.filter((t) => t.pop) },
  ].filter((l) => l.list.length > 0);
  return (
    <div className="fixed top-[var(--chrome-top)] left-2 right-2 sm:left-auto sm:right-3 z-[90] flex flex-col gap-2 pointer-events-none">
      {lanes.map((l) => (
        <div key={l.key} className="flex flex-col gap-2 [&>*:nth-child(n+3)]:hidden sm:[&>*:nth-child(n+3)]:block">
          {l.list.slice().reverse().map((t) => (
            <ErrorBoundary key={`${t.accountId ?? "app"}:${t.id}`} scope="toast-card" fallback={null}>
              <ToastCard
                t={t}
                splitConfig={t.accountId ? splitByAccount.get(t.accountId) ?? null : null}
                creatorProfile={t.accountId ? profileByAccount.get(t.accountId) : undefined}
              />
            </ErrorBoundary>
          ))}
        </div>
      ))}
    </div>
  );
}

export const clockInReminderMod = lazyModule(() => import("./ClockInReminder"));

function ClockInReminderHost() {
  const user = useOptionalUser()?.user ?? null;
  const chatter = useOptionalChatter()?.chatter ?? null;
  const chatterOnly = !user && !!chatter;
  const { mod, failed, retry } = useLazyModuleState(clockInReminderMod, chatterOnly, false);
  useEffect(() => {
    if (!failed) return;
    const t = setTimeout(retry, 30_000);
    return () => clearTimeout(t);
  }, [failed, retry]);
  if (!chatterOnly || !mod) return null;
  return <mod.ClockInReminder chatterId={chatter.chatter_id ?? null} />;
}

function NoticeBridge() {
  useEffect(() => onNotice((n) => pushToast({
    id: n.id,
    accountId: null,
    typeKey: null,
    rawType: n.label,
    user: null,
    text: n.text,
    createdAt: Date.now(),
    bubble: false,
    href: null,
    expiresAt: Date.now() + TOAST_TTL_MS,
  })), []);
  return null;
}

export function NotificationToaster() {
  useAccessChangeNotices();
  return (
    <>
      <NotificationDeltaPoller />
      <InboxRealtimeListener />
      <ErrorBoundary scope="clock-in-reminder" fallback={null}><ClockInReminderHost /></ErrorBoundary>
      <NoticeBridge />
      <ToastStack />
    </>
  );
}
