"use client";


import { useState } from "react";

import { fmtPrice } from "@/lib/format";
import type { Msg, Session } from "@/lib/training";
import { useTrainingActions } from "@/lib/training";
import { cn } from "@/lib/utils";

const BTN = "h-8 rounded-full px-3.5 text-[13px] font-medium disabled:opacity-50";

export function LiveFanBox({ sessionId, session, fan }: { sessionId: string; session: Session; fan: string }) {
  const { fanLine, end } = useTrainingActions(sessionId);
  const [draft, setDraft] = useState("");
  const pending = session.messages.filter((m: Msg) => m.side === "trainee" && m.price_cents > 0 && m.ppv_status === "locked");
  const send = () => {
    const text = draft.trim();
    if (!text) return;
    fanLine.mutate({ text }, { onSuccess: () => setDraft("") });
  };
  return (
    <section aria-label={`Write as ${fan}`} className="border-t border-[var(--inf-rule,var(--color-border))] bg-[var(--inf-card,var(--color-bg-elev-1))] px-5 py-3">
      {pending.length > 0 && (
        <ul aria-label="The Creator's locked sets" className="mb-3 flex flex-col gap-2">
          {pending.map((m) => (
            <li key={m.id} className="flex flex-wrap items-center gap-2 text-[13px]">
              <span className="min-w-0 flex-1 truncate">The Creator sent a set for <strong>{fmtPrice(m.price_cents)}</strong>{m.text ? `: “${m.text}”` : ""}</span>
              <button type="button" disabled={fanLine.isPending} className={cn(BTN, "bg-ok/15 text-ok hover:bg-ok/25")}
                onClick={() => fanLine.mutate({ ppv: { message_id: m.id, outcome: "unlocked" } })}>He Buys</button>
              <button type="button" disabled={fanLine.isPending} className={cn(BTN, "bg-[var(--color-bg-elev-2)] text-fg-dim hover:text-fg")}
                onClick={() => fanLine.mutate({ ppv: { message_id: m.id, outcome: "ignored" } })}>He Passes</button>
            </li>
          ))}
        </ul>
      )}
      <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <input aria-label={`Message as ${fan}`} value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={1000}
          placeholder={`Write as ${fan}…`}
          className="h-9 min-w-0 flex-1 rounded-full border border-border bg-bg px-4 text-sm text-fg placeholder:text-muted focus:border-accent focus:outline-none" />
        <button type="submit" disabled={!draft.trim() || fanLine.isPending} className={cn(BTN, "bg-accent text-white hover:bg-accent-hover")}>Send</button>
        <button type="button" disabled={end.isPending} onClick={() => end.mutate()} className={cn(BTN, "text-[var(--inf-accent-text,var(--color-accent))] hover:bg-bg-elev-2")}>
          {end.isPending ? "Scoring…" : "End and Score"}
        </button>
      </form>
      {(fanLine.error || end.error) && <p role="alert" className="mt-2 text-xs text-err">{(fanLine.error ?? end.error)?.message}</p>}
    </section>
  );
}
