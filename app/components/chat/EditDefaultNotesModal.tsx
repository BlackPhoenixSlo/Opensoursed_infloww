"use client";

import { useReducer, useRef } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { IfButton, IfModal } from "@/components/ui/infloww";
import { DEFAULT_FAN_NOTE } from "@/lib/appliedSettings";
import { patchSettingsBlob } from "@/lib/settingsBlob";
import {
  LABELS_WARN_CHARS, buildPayload, canSubmit, editDefaultNotesReducer, labelsLength, splitLabels,
} from "./editDefaultNotesForm";

export function EditDefaultNotesModal({ initial, aiLabels, onClose }: {
  initial: string; aiLabels: Record<string, string>; onClose: () => void;
}) {
  const qc = useQueryClient();
  const [form, dispatch] = useReducer(editDefaultNotesReducer, { text: initial });
  const busy = useRef(false);
  const save = useMutation({
    mutationFn: (payload: ReturnType<typeof buildPayload>) => patchSettingsBlob(qc, "messaging", payload),
    onSuccess: onClose,
    onSettled: () => { busy.current = false; },
  });
  const done = () => {
    if (busy.current || !canSubmit(form)) return;
    busy.current = true;
    save.mutate(buildPayload(form, DEFAULT_FAN_NOTE));
  };
  const { ai, you } = splitLabels(form.text, aiLabels);
  const tooLong = labelsLength(form.text) > LABELS_WARN_CHARS;

  return createPortal(
    <IfModal title="Edit default notes" width={640} keyboard onClose={onClose}
      footer={
        <>
          {save.error && <p role="alert" className="mr-auto min-w-0 flex-1 text-err">{save.error.message}</p>}
          <IfButton onClick={onClose}>Cancel</IfButton>
          <IfButton onClick={() => dispatch({ type: "reset", builtIn: DEFAULT_FAN_NOTE })}>Reset to default</IfButton>
          <IfButton variant="primary" disabled={save.isPending || !canSubmit(form)} onClick={done}>Save as default</IfButton>
        </>
      }
    >
      <p className="mb-3 text-fg-dim">
        This is the note layout for every fan. New fans show it as is. AI fills the lines it knows on the next sync
        using your order and labels. Hand-edited notes are never changed.
      </p>
      <textarea
        autoFocus
        aria-label="Default notes"
        value={form.text}
        maxLength={2000}
        rows={9}
        onChange={(e) => dispatch({ type: "edit", text: e.target.value })}
        className="block w-full resize-y rounded-md border border-border bg-bg px-3 py-2 text-fg focus:border-accent focus:outline-none"
      />
      <p className="mt-2 text-fg-dim" data-testid="note-fill-split">
        AI fills: {ai.join(", ") || "—"} · You fill: {you.join(", ") || "—"}
      </p>
      {tooLong && (
        <p role="status" className="mt-1 text-warn">
          Labels alone take {labelsLength(form.text)} of the 200 characters OnlyFans allows, so less room is left for what AI fills.
        </p>
      )}
    </IfModal>,
    document.body,
  );
}
