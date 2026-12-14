"use client";


import { Trash2 } from "lucide-react";
import { useReducer } from "react";

import { InsightsBlock, RULE } from "@/components/chat/FanDrawerParts";
import { MP } from "@/lib/messagesPro";
import { useNoteActions, useTrainingNotes, type Msg } from "@/lib/training";
import { cn } from "@/lib/utils";
import { timeLabel } from "../thread";
import { buildPayload, INITIAL_NOTE, noteFormReducer } from "./noteForm";

const short = (t: string, n = 48) => (t.length > n ? `${t.slice(0, n - 1)}…` : t);

export function PracticeNotes({ sessionId, messages, onJump }: {
  sessionId: string;
  messages: Msg[];
  onJump: (ids: (number | string)[]) => void;
}) {
  const notesQ = useTrainingNotes(sessionId, true);
  const { add, remove } = useNoteActions(sessionId);
  const [form, dispatch] = useReducer(noteFormReducer, INITIAL_NOTE);
  const payload = buildPayload(form);
  const lines = messages.filter((m) => m.side === "trainee" && typeof m.id === "number");
  const lineText = (id: number | null) => {
    const m = id == null ? undefined : messages.find((x) => x.id === id);
    return m ? (m.text || (m.price_cents ? `PPV $${m.price_cents / 100}` : "Media")) : null;
  };
  const save = () => {
    if (payload) add.mutate(payload, { onSuccess: () => dispatch({ type: "saved" }) });
  };

  return (
    <>
      <InsightsBlock title="New note">
        <form className="flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <label className={cn(MP.insights.metricKey, "text-fg-dim")} htmlFor="training-note-about">About</label>
          <select id="training-note-about" value={form.about} onChange={(e) => dispatch({ type: "about", value: e.target.value })}
            className={cn(MP.ours.PracticeNotes.about, "border-border bg-[var(--inf-card,var(--color-bg))]")}>
            <option value="">The whole chat</option>
            {lines.map((m) => <option key={m.id} value={String(m.id)}>“{short(m.text || "PPV / media")}”</option>)}
          </select>
          <textarea aria-label="Note" value={form.text} onChange={(e) => dispatch({ type: "text", value: e.target.value })} maxLength={1000} rows={3}
            placeholder="What should they do differently?"
            className={cn(MP.ours.PracticeNotes.note, "border-border bg-[var(--inf-card,var(--color-bg))] resize-y")} />
          <div className="flex items-center justify-between gap-2">
            <span className={cn(MP.insights.metricKey, "text-fg-dim")}>Only trainers see notes.</span>
            <button type="submit" disabled={!payload || add.isPending}
              className={cn(MP.ours.PracticeNotes.add, "shrink-0 whitespace-nowrap bg-[var(--inf-accent,var(--color-accent))] text-white disabled:opacity-40")}>
              {add.isPending ? "Saving…" : "Add Note"}
            </button>
          </div>
          {add.error && <p role="alert" className="text-xs text-err">{add.error.message}</p>}
        </form>
      </InsightsBlock>

      <InsightsBlock title="Notes">
        {notesQ.isError ? (
          <p role="alert" className="text-xs text-err">{notesQ.error.message}</p>
        ) : !notesQ.data ? (
          <p role="status" className={cn(MP.insights.metricPlain, "text-fg-dim")}>Loading…</p>
        ) : notesQ.data.length === 0 ? (
          <p className={cn(MP.insights.metricPlain, "text-fg-dim")}>No notes yet.</p>
        ) : (
          <ul aria-label="Notes" className="flex flex-col">
            {notesQ.data.map((n, i) => {
              const quote = lineText(n.message_id);
              return (
                <li key={n.id}>
                  {i > 0 && <div className={RULE} />}
                  <div className="flex items-start gap-2">
                    <div className="min-w-0 flex-1">
                      <p className={cn(MP.insights.metricKey, "text-fg-dim")}>{n.author} · {timeLabel(n.created_at)}</p>
                      {quote && (
                        <button type="button" onClick={() => onJump([n.message_id!])}
                          className={cn(MP.ours.PracticeNotes.quote, "block max-w-full truncate text-left italic text-[var(--inf-accent-text,var(--color-accent))] hover:underline")}>
                          on “{short(quote, 60)}”
                        </button>
                      )}
                      <p className={cn(MP.insights.metricPlain, MP.ours.PracticeNotes.body, "whitespace-pre-wrap break-words")}>{n.text}</p>
                    </div>
                    {n.mine && (
                      <button type="button" aria-label="Delete note" title="Delete note" disabled={remove.isPending}
                        onClick={() => remove.mutate(n.id)} className="grid size-6 shrink-0 place-items-center rounded text-fg-dim hover:text-err">
                        <Trash2 aria-hidden className="size-3.5" />
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </InsightsBlock>
    </>
  );
}
