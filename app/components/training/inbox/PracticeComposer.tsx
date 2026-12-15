"use client";


import { Lightbulb, MessageCircle } from "lucide-react";
import { useLayoutEffect, useRef, type KeyboardEvent } from "react";

import { EmojiPickerButton } from "@/components/chat/EmojiPickerButton";
import { QuickEmojiRow } from "@/components/chat/EmojiFavourites";
import { ComposerButtonRow, ComposerToolbar, PILL, PILL_ICON, PILL_LABEL } from "@/components/chat/ComposerToolbar";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { canSend, type Action, type ChatState } from "../trainingChatState";

export function PracticeComposer({ state, dispatch, onSend, scriptsOpen, onScripts, notice, hint, hinting, onHint, onCloseHint }: {
  state: ChatState;
  dispatch: (a: Action) => void;
  onSend: () => void;
  scriptsOpen: boolean;
  onScripts?: () => void;
  notice: string | null;
  hint?: string | null;
  hinting?: boolean;
  onHint?: () => void;
  onCloseHint?: () => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [state.draft]);
  const slash = state.draft.startsWith("/");
  const ready = canSend(state) && !slash;
  const insert = (e: string) => dispatch({ type: "edit", text: state.draft + e });
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    if (ready) onSend();
  };
  const vault = () => dispatch({ type: "openPicker" });
  return (
    <div className={cn(MP.composer.root, "@container shrink-0 border-[var(--inf-rule,var(--color-border))] bg-[var(--inf-pane,var(--color-panel))]")}>
      {(state.error || notice) && (
        <div role={state.error ? "alert" : "status"}
          className="mx-3 mt-3 flex items-center gap-2 rounded-md border border-accent/40 bg-accent/10 px-3 py-1.5 text-xs text-[var(--inf-accent-text,var(--color-accent))]">
          <span className="flex-1 min-w-0">{state.error ?? notice}</span>
          {state.error && (
            <button type="button" aria-label="Dismiss" onClick={() => dispatch({ type: "clearError" })}
              className="shrink-0 text-fg-dim hover:text-fg">✕</button>
          )}
        </div>
      )}
      {hint && (
        <div role="status" aria-label="Hint"
          className={cn(MP.ours.PracticeComposer.hint, "flex items-start border-warn/40 bg-warn/10 text-fg")}>
          <Lightbulb aria-hidden className="mt-0.5 size-4 shrink-0 text-warn" />
          <span className="flex-1 min-w-0">{hint}</span>
          <button type="button" aria-label="Dismiss hint" onClick={onCloseHint} className="shrink-0 text-fg-dim hover:text-fg">✕</button>
        </div>
      )}
      <ComposerButtonRow
        emoji={<EmojiPickerButton onInsert={insert} align="left" triggerClassName={MP.composer.buttonRowButton} messagesPro />}
        favourites={null}
        quick={<QuickEmojiRow onInsert={insert} />}
        ai={onHint ? (
          <button type="button" data-tour="hint" onClick={onHint} disabled={hinting} title="Stuck? Get a hint" aria-label="Get a hint"
            className={cn(PILL, "shrink-0 whitespace-nowrap bg-[var(--inf-scripts-pill,var(--color-bg-elev-2))] text-fg-dim hover:text-fg disabled:opacity-50")}>
            <Lightbulb {...PILL_ICON} /><span className={cn(PILL_LABEL, "whitespace-nowrap")}>{hinting ? "…" : "Hint"}</span>
          </button>
        ) : null}
        scripts={onScripts ? (
          <button type="button" onClick={onScripts} aria-pressed={scriptsOpen} title="Scripts"
            className={cn(PILL, "bg-[var(--inf-scripts-pill,var(--color-bg-elev-2))] text-[var(--inf-accent-text,var(--color-accent))]", scriptsOpen && "bg-accent/25")}>
            <MessageCircle {...PILL_ICON} /><span className={PILL_LABEL}>Scripts</span>
          </button>
        ) : null}
        timed={null}
        ppvOpen={!!state.picker}
        ppvHeld={false}
        onTogglePpv={() => (state.picker ? dispatch({ type: "closePicker" }) : dispatch({ type: "openPicker", prefill: { price: "15" } }))}
      />
      <div className="flex min-w-0">
        <textarea ref={ref} data-tour="message" aria-label="Message" rows={1} value={state.draft}
          placeholder={onScripts ? 'Press "/" + keyword to quickly search scripts' : "Write to him…"}
          onChange={(e) => dispatch({ type: "edit", text: e.target.value })} onKeyDown={onKey}
          className={cn(MP.composer.input, MP.ours.Composer.input,
            "w-full bg-transparent placeholder:text-muted placeholder:truncate focus:outline-none resize-none overflow-y-auto")} />
      </div>
      <ComposerToolbar
        gif={null}
        tag={null}
        vaultOn={false}
        vaultDisabled={false}
        scheduleOn={false}
        canSend={ready}
        sendLabel="Send"
        inflight={state.inFlight}
        onUploadFiles={vault}
        onVault={vault}
        onCalendar={() => dispatch({ type: "note", text: "Scheduling isn’t part of practice. Send it now." })}
        onSend={onSend}
        accountId={null}
        aa={null}
      />
    </div>
  );
}
