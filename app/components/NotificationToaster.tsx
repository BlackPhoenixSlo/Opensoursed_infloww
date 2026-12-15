"use client";


import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { ErrorBoundary } from "@/components/ErrorBoundary";
import { moreLabel } from "@/components/chat/msgNotif";
import { FanOnlineDot, ONLINE_DOT_TOP_RIGHT } from "@/components/chat/OnlineDot";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { useAccessChangeNotices } from "@/hooks/useAccessChangeNotices";
import { useInboxRealtime } from "@/hooks/useInboxRealtime";
import { useCachedSplitInboxConfig } from "@/hooks/useSplitInbox";
import { lazyModule, useLazyModuleState } from "@/lib/lazyModule";
import { proxyImage } from "@/lib/mediaUrl";
import { onNotice } from "@/lib/notices";
import { onNotificationClick } from "@/lib/notificationLink";
import { labelFor, stickerFor } from "@/lib/notifText";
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

function ToastCard({ t }: { t: Toast }) {
  const splitConfig = useCachedSplitInboxConfig(t.accountId);
  const inboxGroup = fanInboxGroup(t.user?.id, splitConfig);
  const avatar = proxyImage(t.user?.avatar ?? null, t.accountId, null, 120);
  const ring = t.msgNotif
    ? "ring-2 ring-red-500 shadow-lg"
    : t.bubble
      ? "ring-1 ring-accent shadow-lg"
      : "ring-1 ring-border";
  const sticker = t.bubble ? "text-base" : "text-xs";
  const body = (
    <div
      className={
        "pointer-events-auto w-auto sm:w-[320px] bg-panel rounded-lg overflow-hidden flex items-start gap-2.5 p-2.5 " +
        ring
      }
      data-testid={t.msgNotif ? "msg-notif-toast" : "notif-toast"}
      title={t.msgNotif ? "Turn off with PopNotif (top right)" : undefined}
    >
      <div className="relative shrink-0">
        <div className="w-9 h-9 rounded-full bg-bg-elev-1 overflow-hidden grid place-items-center relative">
          {avatar ? (
            <img src={avatar} alt="" loading="lazy" decoding="async" className="w-full h-full object-cover" />
          ) : (
            <span className="text-[11px] text-fg-dim">
              {(t.user?.name || t.user?.username || "?").slice(0, 1).toUpperCase()}
            </span>
          )}
          <span className={`absolute -bottom-1 -right-1 ${sticker}`} aria-hidden>
            {stickerFor(t.typeKey)}
          </span>
        </div>
        {t.user?.id != null && <FanOnlineDot accountId={t.accountId} fanId={t.user.id} className={ONLINE_DOT_TOP_RIGHT} />}
      </div>
      <div className="min-w-0 flex-1">
        <div className="text-[12px] text-fg leading-snug">
          {t.user?.name && <span className="font-medium">{t.user.name} </span>}
          <span className="text-fg-dim">{t.text}</span>
        </div>
        <div className="text-[10px] text-fg-dim mt-0.5 flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 min-w-0">
            <span className="truncate">{t.msgNotif ? moreLabel(t.msgNotif.creator, t.msgNotif.more) : labelFor(t.typeKey, t.rawType)}</span>
            {inboxGroup != null && (
              <span
                data-inbox-group={inboxGroup}
                title={`Split Inbox: Inbox ${inboxGroup}`}
                className="shrink-0 px-1 rounded bg-bg-elev-1 border border-border tabular-nums"
              >
                Inbox {inboxGroup}
              </span>
            )}
          </span>
          {t.href && (
            <span className="text-fg-dim/80 hover:text-fg underline underline-offset-2">
              Open chat ↗
            </span>
          )}
        </div>
      </div>
      {t.action && (
        <button
          type="button"
          onClick={() => { t.action?.run(); dismissToast(t.accountId, t.id); }}
          className="text-[11px] px-2 h-10 sm:h-6 rounded border border-border hover:bg-bg-elev-1 shrink-0"
        >
          {t.action.label}
        </button>
      )}
      <button
        type="button"
        onClick={(e) => { e.preventDefault(); e.stopPropagation(); dismissToast(t.accountId, t.id); }}
        className="text-fg-dim hover:text-fg text-[11px] w-10 h-10 sm:w-5 sm:h-5 grid place-items-center rounded hover:bg-bg-elev-1"
        aria-label="Dismiss"
      >
        ✕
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
}

function ToastStack() {
  const toasts = useToastStack();
  const qc = useQueryClient();
  useEffect(() => nameLateToasts(qc), [qc]);
  if (toasts.length === 0) return null;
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
              <ToastCard t={t} />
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
