"use client";


import Link from "next/link";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { TriangleAlert, X } from "lucide-react";

import {
  AGENCY_NOTIFICATIONS_KEY, consentFixHref, pinnedName, useAgencyList, useAgencyPinned, useAgencyUnread,
  type AgencyNotification,
} from "@/components/agencyNotificationsQuery";
import { relay } from "@/lib/relay";
import { useSettingsBlob } from "@/lib/settingsBlob";
import { cn } from "@/lib/utils";

export {
  AGENCY_NOTIFICATIONS_KEY, consentFixHref, pinnedName, useAgencyPinned, useAgencyUnread,
  type AgencyNotification,
};

export const KIND_LABELS = {
  role_changed: "Role changes",
  employee_deactivated: "Employee deactivations",
  message_unsent: "Unsent messages",
  clock_in_missed: "Missed clock-ins",
  session_dead: "Creator logged out",
  ultra_done: "Ultra plan finished",
  promo_keep_running: "Keep running promos",
} as const;
type Kind = keyof typeof KIND_LABELS;

export function AgencyFeed() {
  const qc = useQueryClient();
  const q = useAgencyList(true);
  const rows = q.data?.notifications ?? [];
  const read = useMutation({
    mutationFn: (id: number | null) =>
      relay.post(id == null ? "/admin/agency-notifications/read-all" : `/admin/agency-notifications/${id}/read`),
    onSettled: () => void qc.invalidateQueries({ queryKey: AGENCY_NOTIFICATIONS_KEY }),
  });
  const dismiss = useMutation({
    mutationFn: (id: number | null) => id == null
      // newest id shown: a row filed since this list was read stays
      ? relay.post("/admin/agency-notifications/dismiss-all", { up_to_id: Math.max(...rows.map((n) => n.id)) })
      : relay.post(`/admin/agency-notifications/${id}/dismiss`),
    onSettled: () => void qc.invalidateQueries({ queryKey: AGENCY_NOTIFICATIONS_KEY }),
  });

  const unread = q.data?.unread ?? 0;
  const pinned = q.data?.pinned ?? [];
  // pinned rows count as unread but read-all skips them
  const readable = unread - pinned.length;

  return (
    <div className="text-sm">
      <div className="flex items-center justify-end gap-2 px-3 py-2 border-b border-border text-xs">
        <button
          type="button"
          disabled={readable <= 0 || read.isPending}
          onClick={() => read.mutate(null)}
          className="text-fg-dim hover:text-fg disabled:opacity-40"
        >
          Mark all read
        </button>
        <button
          type="button"
          disabled={rows.length === 0 || dismiss.isPending}
          onClick={() => dismiss.mutate(null)}
          className="text-fg-dim hover:text-fg disabled:opacity-40"
        >
          Clear all
        </button>
      </div>
      {q.isLoading && <div className="px-3 py-4 text-fg-dim">Loading…</div>}
      {pinned.length > 0 && (
        <ul aria-label="Needs action">
          {pinned.map((n) => {
            const fix = consentFixHref(n.account_id);
            const body = (
              <div className="flex items-start gap-2">
                <TriangleAlert aria-hidden className="mt-0.5 w-4 h-4 shrink-0 text-warn" />
                <div className="min-w-0">
                  <div className="text-sm text-fg font-medium">{n.text}</div>
                  <div className="text-[11px] text-fg-dim mt-0.5">
                    {when(n.created_at)} · clears itself once solved
                  </div>
                </div>
              </div>
            );
            return (
              <li key={n.id} data-testid="agency-pinned" className="border-b border-border/40 bg-[rgba(255,161,95,.12)]">
                {fix
                  ? <Link href={fix} className="block px-3 py-2 hover:bg-[rgba(255,161,95,.2)]">{body}</Link>
                  : <div className="px-3 py-2">{body}</div>}
              </li>
            );
          })}
        </ul>
      )}
      {!q.isLoading && rows.length === 0 && pinned.length === 0 && (
        <div className="px-3 py-6 text-center text-fg-dim">No agency notifications yet.</div>
      )}
      <ul>
        {rows.map((n) => {
          const onClick = () => { if (!n.read) read.mutate(n.id); };
          const cls = "block flex-1 min-w-0 text-left px-3 py-2";
          const body = (
            <>
              <div className={cn("text-sm", n.read ? "text-fg-dim" : "text-fg font-medium")}>{n.text}</div>
              <div className="text-[11px] text-fg-dim mt-0.5">{when(n.created_at)}</div>
            </>
          );
          const href = hrefOf(n);
          return (
            <li key={n.id} className={cn(
              "flex items-start border-b border-border/40 last:border-0 hover:bg-bg-elev-2",
              !n.read && "bg-accent/5",
            )}>
              {href
                ? <Link href={href} onClick={onClick} className={cls}>{body}</Link>
                : <button type="button" onClick={onClick} className={cls}>{body}</button>}
              <button
                type="button"
                aria-label="Dismiss"
                title="Dismiss"
                disabled={dismiss.isPending}
                onClick={() => dismiss.mutate(n.id)}
                className="shrink-0 m-1.5 w-8 h-8 sm:w-6 sm:h-6 grid place-items-center rounded text-fg-dim hover:text-fg hover:bg-bg-elev-1"
              >
                <X aria-hidden className="w-4 h-4" />
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function hrefOf(n: AgencyNotification): string | null {
  const href = (n.data as { href?: unknown } | null)?.href;
  return typeof href === "string" && href.startsWith("/") && !href.startsWith("//") ? href : null;
}

export function AgencyKindSwitches() {
  const blob = useSettingsBlob<{ notifications?: Partial<Record<Kind, boolean>> }>("preferences", {});
  const current = blob.value.notifications ?? {};
  return (
    <div className="px-3 py-2 border-b border-border space-y-1" data-testid="agency-kind-switches">
      {(Object.keys(KIND_LABELS) as Kind[]).map((k) => (
        <label key={k} className="flex items-center justify-between gap-2 text-xs">
          <span>{KIND_LABELS[k]}</span>
          <input
            type="checkbox"
            checked={current[k] !== false}
            disabled={!blob.loaded || blob.save.saving}
            onChange={(e) => blob.commit({ notifications: { ...current, [k]: e.target.checked } })}
          />
        </label>
      ))}
      {blob.save.error && <div className="text-err text-xs">{blob.save.error}</div>}
    </div>
  );
}

function when(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
