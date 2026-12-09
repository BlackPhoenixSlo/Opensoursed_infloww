"use client";


import Link from "next/link";
import { ArrowDownLeft, ArrowUpRight, Clock, Eye, Megaphone, Paperclip, ShoppingBag, Users } from "lucide-react";

import { Badge } from "@/components/ui/primitives";
import FanAvatar from "@/components/messages/FanAvatar";
import { fmtDuration } from "@/lib/format";
import { fmtCents, fmtPrice } from "@/lib/messageFormat";
import { ofPreviewText } from "@/lib/ofRichText";
import { cn, fmtRelTime } from "@/lib/utils";

import type { PaidMessageRow } from "@/hooks/usePaidMessages";
import { onPopoutClick } from "@/lib/nav";

interface Props {
  row: PaidMessageRow;
}

const AUTOMATION_LABELS: Record<string, string> = {
  welcome_chatter_for_info: "Info-gather",
  // Pre-rename token on old rows.
  of_ai_chat: "Info-gather",
  welcome: "Welcome",
  // Retired engine: legacy label so old rows still render.
  deep_convo: "Deep Convo",
  followup: "Follow-up",
  autoreply: "Auto-reply",
  reply_mass_funnel: "Funnel reply",
  send_mass_message: "Mass message",
  mass_nudge: "Mass nudge",
  online_blast: "Online blast",
  nudge_online: "Online nudge",
  detected_blast: "Detected mass message",
  gen_info: "Profiler",
  ai_chatter: "AI Chatter",
  ai_upseller: "AI Upseller",
  full_ai_chat: "Full AI",
  full_ai_live: "Full AI",
};

export function automationLabel(kind?: string | null): string | null {
  if (!kind) return null;
  return AUTOMATION_LABELS[kind] ?? kind;
}

export default function MessageRowGeneric({ row }: Props) {
  if (row.is_mass_summary) return <MassSummaryRow row={row} />;

  const previewBody = ofPreviewText(row.body);
  const direction = row.direction ?? "out";
  const isInbound = direction === "in";
  const isSystem = direction === "system";
  const isPriced = row.price_cents > 0;
  const isPaid = row.is_paid;

  return (
    <Link
      href={`/messages-pro/${row.account_id}/${row.fan_id}`}
      onClick={(e) => onPopoutClick(e, `/messages-pro/${row.account_id}/${row.fan_id}`)}
      className="block group"
    >
      <div
        className={cn(
          "flex gap-3 p-3 border border-border rounded-xl bg-panel hover:border-border-light transition-colors",
          isInbound && "border-l-2 border-l-accent/40",
        )}
      >
        <FanAvatar
          url={row.fan.avatar_url}
          accountId={row.account_id}
          alt={row.fan.username ?? "fan"}
          fanId={row.fan_id}
        />

        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 md:flex-wrap">
            <div className="flex items-center gap-2 min-w-0">
              <DirectionChip direction={direction} />
              <span className="font-medium text-fg text-sm truncate">
                @{row.fan.username || row.fan_id}
              </span>
              {row.fan.display_name && (
                <span className="hidden md:inline text-xs text-fg-dim truncate">
                  ({row.fan.display_name})
                </span>
              )}
            </div>
            <div className="ml-auto shrink-0 flex flex-col items-end md:flex-row md:items-center md:gap-2">
              {isPriced && (
                <span className="text-sm font-semibold text-fg">
                  {fmtPrice(row.price_cents)}
                </span>
              )}
              <span className="text-xs text-fg-dim">
                {fmtRelTime(row.sent_at)}
              </span>
            </div>
          </div>

          <div className="mt-1 text-xs text-fg-dim line-clamp-1 md:line-clamp-3 break-words">
            {previewBody || <em className="text-muted">(no text)</em>}
          </div>

          <div className="mt-2 flex items-center gap-2 flex-wrap">
            {row.media_count > 0 && (
              <Badge color="muted">
                <Paperclip size={12} aria-hidden />
                <span>{row.media_count}</span>
              </Badge>
            )}

            {row.is_tip && (
              <Badge color="info">TIP</Badge>
            )}

            {row.is_unsent && (
              <Badge color="warn" title={row.unsent_reason ? `Unsent (${row.unsent_reason})` : "Unsent"}>
                UNSENT
              </Badge>
            )}

            {row.reply_seconds != null && (
              <Badge color="muted" title="Reply time: since the fan's previous message">
                <Clock size={12} aria-hidden />
                <span>{fmtDuration(row.reply_seconds) || "0:00"}</span>
              </Badge>
            )}

            {isPriced && !isSystem && (
              isPaid ? (
                <Badge color="ok">PAID</Badge>
              ) : (
                <Badge color="muted">UNPAID</Badge>
              )
            )}

            {!isInbound && (automationLabel(row.automation_kind) ? (
              <Badge color="muted" className="!px-1.5 !text-[10px]">
                <Megaphone size={10} aria-hidden />
                <span>{automationLabel(row.automation_kind)}</span>
              </Badge>
            ) : row.employee_name ? (
              <span className="text-[11px] text-fg-dim">
                by {row.employee_name}
              </span>
            ) : null)}

            <span className="hidden md:inline ml-auto text-xs text-fg-dim group-hover:text-accent">
              ↗ open chat
            </span>
          </div>
        </div>
      </div>
    </Link>
  );
}

function MassSummaryRow({ row }: Props) {
  const previewBody = ofPreviewText(row.body);
  const isPriced = row.price_cents > 0;
  const label = automationLabel(row.automation_kind) ?? "Mass message";

  return (
    <div className="flex gap-3 p-3 border border-border rounded-xl bg-panel border-l-2 border-l-warn/50">
      <div className="w-10 h-10 rounded-full bg-warn/10 border border-warn/30 grid place-items-center flex-shrink-0 text-warn">
        <Megaphone size={16} aria-hidden />
      </div>

      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2 md:flex-wrap">
          <div className="flex items-center gap-2 min-w-0 flex-wrap md:flex-nowrap">
            <Badge color="warn" className="!px-1.5 shrink-0">
              <span>MASS</span>
            </Badge>
            <span className="font-medium text-fg text-sm shrink-0">{label}</span>
            {row.funnel_name && (
              <span className="text-xs text-fg-dim truncate">· {row.funnel_name}</span>
            )}
            {(row.sender_name || row.employee_name) && (
              <span className="text-[11px] text-fg-dim truncate">
                {row.sender_name || `by ${row.employee_name}`}
              </span>
            )}
          </div>
          <div className="ml-auto shrink-0 flex flex-col items-end md:flex-row md:items-center md:gap-2">
            {isPriced && (
              <span className="text-sm font-semibold text-fg">
                {fmtPrice(row.price_cents)}
              </span>
            )}
            <span className="text-xs text-fg-dim">
              {fmtRelTime(row.sent_at)}
            </span>
          </div>
        </div>

        <div className="mt-1 text-xs text-fg-dim line-clamp-1 md:line-clamp-3 break-words">
          {previewBody || <em className="text-muted">(no text)</em>}
        </div>

        <div className="mt-2 flex items-center gap-2 flex-wrap">
          <Badge color="muted">
            <Users size={12} aria-hidden />
            <span>{row.recipient_count ?? 0} sent</span>
          </Badge>
          {(row.viewed_count ?? 0) > 0 && (
            <Badge color="muted">
              <Eye size={12} aria-hidden />
              <span>{row.viewed_count} viewed</span>
            </Badge>
          )}
          {(row.purchased_count ?? 0) > 0 && (
            <Badge color="ok" title="Purchases recorded on this broadcast's copies">
              <ShoppingBag size={12} aria-hidden />
              {/* Sales from our own rows: a floor when the blast went to a list we hold few copies of. */}
              <span>{row.purchased_count} bought · {fmtCents(row.earnings_cents ?? 0)}</span>
            </Badge>
          )}
          {row.is_unsent && <Badge color="warn">UNSENT</Badge>}
          {row.media_count > 0 && (
            <Badge color="muted">
              <Paperclip size={12} aria-hidden />
              <span>{row.media_count}</span>
            </Badge>
          )}
        </div>
      </div>
    </div>
  );
}

function DirectionChip({ direction }: { direction: "in" | "out" | "system" }) {
  if (direction === "in") {
    return (
      <Badge color="muted" className="!px-1.5 shrink-0">
        <ArrowDownLeft size={11} aria-hidden />
        <span className="hidden md:inline">from fan</span>
      </Badge>
    );
  }
  if (direction === "out") {
    return (
      <Badge color="muted" className="!px-1.5 shrink-0">
        <ArrowUpRight size={11} aria-hidden />
        <span className="hidden md:inline">from us</span>
      </Badge>
    );
  }
  return (
    <Badge color="warn" className="!px-1.5 shrink-0">
      <span>system</span>
    </Badge>
  );
}
