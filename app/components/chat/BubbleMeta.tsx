"use client";

import { useEffect, useState } from "react";
import { Clock } from "lucide-react";

import { relayNow } from "@/lib/ageClock";
import type { OFMessage } from "@/lib/relay";
import { clockTime } from "@/lib/format";
import type { RetryOpts } from "@/lib/sendStash";
import { MP } from "@/lib/messagesPro";
import { useUpdatingBanner } from "@/lib/deployNotice";
import { cn } from "@/lib/utils";

function fmtTime(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return clockTime(d);
}

type TimeRowProps = {
  side: "left" | "right";
  createdAt?: string;
  scheduled: boolean;
  receipt: "delivered" | "seen" | null;
  employeeLabel?: string | null;
  unattributed?: boolean;
};

const rowTime = ({ createdAt, scheduled }: TimeRowProps) => (scheduled ? "" : fmtTime(createdAt));

const rowShows = (time: string, { receipt, employeeLabel, unattributed }: TimeRowProps) =>
  !!(time || receipt || employeeLabel || unattributed);

export function timeRowShows(props: TimeRowProps): boolean {
  return rowShows(rowTime(props), props);
}

export function BubbleTimeRow(props: TimeRowProps) {
  const { side, createdAt, receipt, employeeLabel, unattributed } = props;
  const time = rowTime(props);
  if (!rowShows(time, props)) return null;
  return (
    <div
      data-time-row=""
      className={cn(
        MP.messageList.time, "flex items-baseline whitespace-nowrap [contain:inline-size] text-fg-dim",
        side === "right" ? "justify-end" : "justify-start",
      )}
    >
      {time && <time dateTime={createdAt}>{time}</time>}
      {receipt && (
        <span
          role="img"
          className={cn(MP.messageList.seen, receipt === "seen" && "text-info")}
          title={receipt === "seen" ? "Seen" : "Delivered"}
          aria-label={receipt === "seen" ? "Seen" : "Delivered"}
        >
          {receipt === "seen" ? "✓✓" : "✓"}
        </span>
      )}
      {(employeeLabel || unattributed) && (
        <span className={cn(MP.messageList.sentBy, "whitespace-nowrap")} title={unattributed ? "No sender recorded" : `Sent by ${employeeLabel}`}>
          {unattributed ? "No sender recorded" : `Sent by ${employeeLabel}`}
        </span>
      )}
    </div>
  );
}

const SLOW_SEND_MS = 3_000;

function SendingMark({ createdAt }: { createdAt?: string }) {
  const since = createdAt ? Date.parse(createdAt) : NaN;
  const [slow, setSlow] = useState(() => since + SLOW_SEND_MS <= relayNow());
  useEffect(() => {
    const wait = since + SLOW_SEND_MS - relayNow();
    if (!(wait > 0)) return;
    const t = setTimeout(() => setSlow(true), wait);
    return () => clearTimeout(t);
  }, [since]);
  if (slow) return <span className="text-warn" data-pending="">still sending…</span>;
  return (
    <span role="img" aria-label="sending" title="Sending" data-pending="" className="text-fg-dim inline-flex">
      <Clock className="size-3" aria-hidden />
    </span>
  );
}

function DiscardButton({ msg, onDiscard }: { msg: OFMessage; onDiscard: (tempId: number) => void }) {
  return (
    <button
      type="button"
      onClick={() => msg._tempId != null && onDiscard(msg._tempId)}
      className="text-fg-dim hover:underline"
      aria-label="Discard message"
      title="Remove this unsent message"
    >
      · discard
    </button>
  );
}

export function BubbleStatusRow({ msg, side, scheduled, pending, failed, onRetry, onDiscard, onCancelScheduled }: {
  msg: OFMessage;
  side: "left" | "right";
  scheduled: boolean;
  pending: boolean;
  failed: boolean;
  onRetry: (tempId: number, opts?: RetryOpts) => void;
  onDiscard?: (tempId: number) => void;
  onCancelScheduled?: (tempId: number) => void;
}) {
  if (!scheduled && !pending && !failed) return null;
  return (
    <div
      className={cn(
        MP.ours.BubbleMeta.status, "text-fg-dim flex items-center flex-wrap",
        side === "right" ? "justify-end" : "justify-start",
      )}
    >
      {scheduled && (
        <ScheduledStatus fireAt={msg._fireAt ?? msg.createdAt} mediaCount={msg.mediaCount ?? 0} />
      )}
      {pending && !scheduled && (msg._uploading ? <span className="text-warn">uploading…</span> : <SendingMark createdAt={msg.createdAt} />)}
      {pending && !scheduled && msg._uploading && onDiscard && <DiscardButton msg={msg} onDiscard={onDiscard} />}
      {scheduled && onCancelScheduled && msg._scheduleJobId != null && (
        <button
          type="button"
          onClick={() => msg._scheduleJobId != null && onCancelScheduled(msg._scheduleJobId)}
          className="text-err hover:underline"
          title="Cancel this scheduled send (for everyone on the account)."
        >
          cancel
        </button>
      )}
      {failed && (
        <>
          <FailedStatus msg={msg} onRetry={onRetry} />
          {onDiscard && <DiscardButton msg={msg} onDiscard={onDiscard} />}
          {/* The "remove N of M" count lives in the tile row, the only place that knows which ids it rendered (MediaStrip `refusedHere`). */}
        </>
      )}
    </div>
  );
}

function FailedStatus({ msg, onRetry }: { msg: OFMessage; onRetry: (tempId: number, opts?: RetryOpts) => void }) {
  const updating = useUpdatingBanner() && !!msg._failedUpdating;
  const consent = msg._failedConsent;
  return (
    <>
      {msg._failedUncertain ? (
        <span className="text-err">not confirmed</span>
      ) : (
        <button
          type="button"
          onClick={() => msg._tempId != null && onRetry(msg._tempId)}
          className="text-err hover:underline"
        >
          {updating ? "App updating — retry soon" : msg._failedPaused ? "Sending paused — retry" : "failed — retry"}
        </button>
      )}
      {msg._failedReason && !updating && (
        <span className="text-err/80" title={msg._failedReason}>
          · {truncate(msg._failedReason, 80)}
        </span>
      )}
      {consent && (
        <button
          type="button"
          onClick={() => msg._tempId != null && onRetry(msg._tempId, { acceptConsent: true })}
          className="text-err hover:underline"
        >
          · accept consent &amp; resend
        </button>
      )}
    </>
  );
}

function truncate(s: string, max: number): string {
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}

function ScheduledStatus({ fireAt, mediaCount = 0 }:
                         { fireAt: string; mediaCount?: number }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => tick((n) => n + 1), 20_000);
    return () => clearInterval(id);
  }, []);
  const clip = mediaCount > 0 ? ` · 📎 ${mediaCount}` : "";
  const ms = new Date(fireAt).getTime() - Date.now();
  const mins = Math.max(1, Math.round(ms / 60_000));
  const label = ms <= 0
    ? `⏱ sending now…${clip}`
    : `⏱ scheduled · ${fmtTime(fireAt)} (in ${mins} min)${clip}`;
  return <span className="text-[var(--inf-accent-text,var(--color-accent))]">{label}</span>;
}
