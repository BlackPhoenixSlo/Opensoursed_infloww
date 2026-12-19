"use client";

import { useEffect, useReducer, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";

import { useActionAllowed } from "@/components/shell/useGrantedPages";
import { useAccountLabel } from "@/hooks/useAccounts";
import { rowCan, useAccountRow } from "@/hooks/useAccountRow";
import { useIfConfirm } from "@/hooks/useIfConfirm";
import { cancelMassMessage, useMassQueueProgress, type MassQueueSending } from "@/hooks/useMassMessages";
import { fmtAgo } from "@/lib/format";
import { cn } from "@/lib/utils";
import { canAsk, dismissals, INITIAL_UNSEND, unsendReducer } from "./massSendingCardState";

export function MassSendingCards({ accountIds }: { accountIds: readonly string[] }) {
  const { sending, dispatch } = useMassQueueProgress(accountIds);
  const qc = useQueryClient();
  const [unsend, act] = useReducer(unsendReducer, INITIAL_UNSEND);
  const { ask, modal } = useIfConfirm();
  const [now, setNow] = useState(() => Date.now());
  const [expanded, setExpanded] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const ticking = sending.length > 0;
  const grouped = sending.length > 1;
  const open = grouped && expanded;

  useEffect(() => {
    if (!ticking) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [ticking]);

  useEffect(() => {
    const timers = dismissals(sending, unsend, Date.now()).map(({ queueId, inMs }) =>
      window.setTimeout(() => dispatch({ type: "dismissed", queueId }), inMs));
    return () => timers.forEach((t) => window.clearTimeout(t));
  }, [sending, unsend, dispatch]);

  useEffect(() => {
    if (!grouped && expanded) setExpanded(false);
  }, [grouped, expanded]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: PointerEvent) => {
      if (unsend.asking !== null) return;
      if (!wrapRef.current?.contains(e.target as Node)) setExpanded(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (unsend.asking !== null) return;
      if (e.key === "Escape") setExpanded(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, unsend.asking]);

  const startUnsend = async ({ queueId, accountId }: MassQueueSending, name: string) => {
    if (!canAsk(unsend, queueId)) return;
    act({ type: "asked", queueId });
    const ok = await ask(
      "Unsend mass message",
      `Unsend ${name}'s mass message from EVERY recipient? This can't be undone.`,
      "Unsend",
    );
    if (!ok) {
      act({ type: "declined", queueId, at: Date.now() });
      return;
    }
    act({ type: "started", queueId });
    try {
      await cancelMassMessage(qc, { id: queueId, accountId });
      act({ type: "succeeded", queueId });
      dispatch({ type: "canceled", queueId, at: Date.now() });
    } catch (e) {
      act({ type: "failed", queueId, message: e instanceof Error ? e.message : String(e), at: Date.now() });
    }
  };

  if (!ticking && !modal) return null;

  const multiCreator = grouped && new Set(sending.map((q) => q.accountId)).size > 1;

  return (
    <div ref={wrapRef} className="relative px-2.5 pt-3">
      {sending.length === 1 && (
        <MassSendingCard
          q={sending[0]}
          now={now}
          pending={unsend.pending.has(sending[0].queueId)}
          error={unsend.errors.get(sending[0].queueId)}
          onUnsend={(name) => void startUnsend(sending[0], name)}
        />
      )}
      {grouped && (
        <MassSendingGroupSummary
          sending={sending}
          now={now}
          open={open}
          onToggle={() => setExpanded((v) => !v)}
        />
      )}
      {open && (
        <div
          role="region"
          aria-label="Sending mass messages"
          className="absolute left-2.5 right-2.5 top-full z-30 mt-1.5 flex max-h-72 flex-col gap-2 overflow-y-auto rounded-lg border border-border bg-bg-elev-1 p-2 shadow-xl"
        >
          {sending.map((q) => (
            <MassSendingCard
              key={q.queueId}
              q={q}
              now={now}
              showCreator={multiCreator}
              pending={unsend.pending.has(q.queueId)}
              error={unsend.errors.get(q.queueId)}
              onUnsend={(name) => void startUnsend(q, name)}
            />
          ))}
        </div>
      )}
      {modal}
    </div>
  );
}

function MassSendingGroupSummary({ sending, now, open, onToggle }: {
  sending: readonly MassQueueSending[];
  now: number;
  open: boolean;
  onToggle: () => void;
}) {
  const inProgress = sending.filter((q) => !q.done).length;
  const doneCount = sending.length - inProgress;
  const newestAt = Math.max(...sending.map((q) => q.startedAt));
  const totalKnown = sending.reduce((sum, q) => sum + (q.total ?? 0), 0);

  const headline = inProgress === sending.length
    ? `${sending.length} messages sending`
    : inProgress === 0
      ? `${sending.length} messages sent`
      : `${sending.length} mass messages`;

  const subline = inProgress === sending.length
    ? (totalKnown > 0 ? `${totalKnown} people · In progress…` : "In progress…")
    : inProgress === 0
      ? (totalKnown > 0 ? `${totalKnown} people · Sent` : "Sent")
      : `${inProgress} in progress · ${doneCount} sent`;

  return (
    <button
      type="button"
      aria-expanded={open}
      onClick={onToggle}
      className="w-full rounded-lg bg-bg-elev-2 px-3 py-2.5 text-left text-[13px] leading-[1.4] transition-colors hover:bg-bg-elev-3"
    >
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="truncate text-fg">
            <span>{headline}</span>
            {" "}
            <span className="text-fg-dim">{fmtAgo(new Date(newestAt).toISOString(), now)}</span>
          </p>
          <p className="truncate text-fg-dim">{subline}</p>
        </div>
        <ChevronDown
          aria-hidden
          className={cn("h-4 w-4 shrink-0 text-fg-dim transition-transform", open && "rotate-180")}
        />
      </div>
    </button>
  );
}

function MassSendingCard({ q, now, showCreator, pending, error, onUnsend }: {
  q: MassQueueSending;
  now: number;
  showCreator?: boolean;
  pending: boolean;
  error: string | undefined;
  onUnsend: (name: string) => void;
}) {
  const allowed = useActionAllowed("mass-message");
  const row = useAccountRow(q.accountId);
  const canUnsend = allowed && !!rowCan(row, "mass_message");
  const name = useAccountLabel(q.accountId);

  return (
    <div className="rounded-lg bg-bg-elev-2 px-3 py-2.5 text-[13px] leading-[1.4]">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-fg">
            <span>{q.total ? `Message sent to ${q.total} ${q.total === 1 ? "person" : "people"}` : "Sending message…"}</span>
            {" "}
            <span className="text-fg-dim">{fmtAgo(new Date(q.startedAt).toISOString(), now)}</span>
          </p>
          <p className="text-fg-dim">
            {showCreator ? `${name} · ` : ""}{q.done ? "Sent" : "In progress…"}
          </p>
        </div>
        {canUnsend && (
          <button
            type="button"
            onClick={() => onUnsend(name)}
            disabled={pending}
            className="shrink-0 font-medium text-accent hover:underline disabled:opacity-50 disabled:no-underline"
          >
            Unsend
          </button>
        )}
      </div>
      {error && <p role="alert" className="mt-1 text-xs text-err">{error}</p>}
    </div>
  );
}
