"use client";

import { IfButton, IfInput, IfModal } from "@/components/ui/infloww";
import type { FanId } from "@/lib/fanId";

import {
  buildNameWrite, canSubmitName, FOLDER_NAME_MAX, type FolderNameWrite, type VaultWrites, type VaultWritesAction,
} from "./vaultWritesForm";

export function VaultNameModal({ noun, w, folders, dispatch, busy, onSubmit }: {
  noun: "folder" | "album";
  w: VaultWrites;
  folders: readonly { id: FanId; name: string }[];
  dispatch: (a: VaultWritesAction) => void;
  busy: boolean;
  onSubmit: (x: FolderNameWrite) => void;
}) {
  const create = w.dialog?.kind === "create";
  const label = `${noun[0].toUpperCase()}${noun.slice(1)} name`;
  const submit = () => {
    const x = buildNameWrite(w, folders);
    if (x && !busy) onSubmit(x);
  };
  const close = () => dispatch({ type: "close" });
  return (
    <IfModal title={create ? `New ${noun}` : `Rename ${noun}`} width={420} onClose={close}
      footer={
        <>
          <IfButton onClick={close}>Cancel</IfButton>
          <IfButton variant="primary" disabled={!canSubmitName(w, folders) || busy} onClick={submit}>
            {busy ? "Saving…" : create ? "Create" : "Rename"}
          </IfButton>
        </>
      }>
      <IfInput autoFocus aria-label={label} placeholder={label} value={w.name} maxLength={FOLDER_NAME_MAX} className="w-full"
        onChange={(e) => dispatch({ type: "edit", name: e.target.value })}
        onKeyDown={(e) => { if (e.key === "Enter") submit(); }} />
      {w.error && <p role="alert" className="mt-2 text-[13px] text-err">{w.error}</p>}
    </IfModal>
  );
}
