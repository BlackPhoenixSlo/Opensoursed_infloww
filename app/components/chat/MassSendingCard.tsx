"use client";

import { useEffect, useReducer, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useActionAllowed } from "@/components/shell/useGrantedPages";
import { useAccountLabel } from "@/hooks/useAccounts";
import { rowCan, useAccountRow } from "@/hooks/useAccountRow";
import { useIfConfirm } from "@/hooks/useIfConfirm";
import { cancelMassMessage, useMassQueueProgress, type MassQueueSending } from "@/hooks/useMassMessages";
import { fmtAgo } from "@/lib/format";
import { canAsk, dismissals, INITIAL_UNSEND, unsendReducer } from "./massSendingCardState";

const MAX_CARDS = 3;

export function MassSendingCards({ accountIds }: { accountIds: readonly string[] }) {
  const { sending, dispatch } = useMassQueueProgress(accountIds);
  const qc = useQueryClient();
  const [unsend, act] = useReducer(unsendReducer, INITIAL_UNSEND);
  const { ask, modal } = useIfConfirm();
  const [now, setNow] = useState(() => Date.now());
  const ticking = sending.length > 0;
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
  const more = sending.length - MAX_CARDS;
  return (
    <div className="flex flex-col gap-2 px-2.5 pt-3">
      {sending.slice(0, MAX_CARDS).map((q) => (
        <MassSendingCard
          key={q.queueId}
          q={q}
          now={now}
          pending={unsend.pending.has(q.queueId)}
          error={unsend.errors.get(q.queueId)}
          onUnsend={(name) => void startUnsend(q, name)}
        />
      ))}
      {more > 0 && <p className="px-1 text-xs text-fg-dim">+{more} more</p>}
      {modal}
    </div>
  );
}

function MassSendingCard({ q, now, pending, error, onUnsend }: {
  q: MassQueueSending;
  now: number;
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
          <p className="text-fg-dim">{q.done ? "Sent" : "In progress…"}</p>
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
