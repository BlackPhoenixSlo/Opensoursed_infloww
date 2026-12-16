"use client";

import { useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { IfButton, IfModal } from "@/components/ui/infloww";
import { patchSettingsBlob } from "@/lib/settingsBlob";

export function EditDefaultNotesModal({ initial, onClose }: { initial: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [text, setText] = useState(initial);
  const busy = useRef(false);
  const save = useMutation({
    mutationFn: (note: string) => patchSettingsBlob(qc, "messaging", { default_fan_note: note }),
    onSuccess: onClose,
    onSettled: () => { busy.current = false; },
  });
  const done = () => {
    if (busy.current) return;
    busy.current = true;
    save.mutate(text);
  };

  return createPortal(
    <IfModal title="Edit default notes" width={640} keyboard onClose={onClose}
      footer={
        <>
          {save.error && <p role="alert" className="mr-auto min-w-0 flex-1 text-err">{save.error.message}</p>}
          <IfButton onClick={onClose}>Cancel</IfButton>
          <IfButton variant="primary" disabled={save.isPending} onClick={done}>Done</IfButton>
        </>
      }
    >
      <p className="mb-3 text-fg-dim">Changes apply only to notes that haven&apos;t been manually edited by any user.</p>
      <textarea
        autoFocus
        aria-label="Default notes"
        value={text}
        maxLength={2000}
        rows={9}
        onChange={(e) => setText(e.target.value)}
        className="block w-full resize-y rounded-md border border-border bg-bg px-3 py-2 text-fg focus:border-accent focus:outline-none"
      />
    </IfModal>,
    document.body,
  );
}
