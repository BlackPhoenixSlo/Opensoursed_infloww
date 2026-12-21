"use client";


import { useState } from "react";

import type { VaultMedia } from "@/lib/relay";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { selectionText } from "@/components/vault/vaultBrowseReducer";
import { hideVaultItem } from "@/components/vault/vaultManageActions";

export default function VaultSelectionBar({
  count,
  hidden = 0,
  hasFolders,
  canRemove,
  busy,
  capped,
  capReason,
  onMove,
  onDelete,
  onNewFolder,
  onDescribe,
  onClear,
  onDownload,
  downloadOff = "",
  downloadLabel: dlLabel = "Download selected",
}: {
  count: number;
  hidden?: number;
  hasFolders: boolean;
  canRemove: boolean;
  busy: string;
  capped: boolean;
  capReason: string;
  onMove: () => void;
  onDelete?: () => void;
  onNewFolder: () => void;
  onDescribe: () => void;
  onClear: () => void;
  onDownload?: () => void;
  downloadOff?: string;
  downloadLabel?: string;
}) {
  const chip = "px-2.5 py-1 rounded-md text-xs border border-border bg-bg-elev-1 hover:text-fg disabled:opacity-50 disabled:cursor-not-allowed";
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-accent/40 bg-accent/5 px-3 py-2">
      <span data-testid="selection-count" className="text-sm font-medium">
        {hidden > 0 ? selectionText(count, hidden) : `${count} selected`}
      </span>
      {hasFolders && (
        <button type="button" title="Add to category" onClick={onMove} disabled={!!busy} className={chip}>
          Add to category
        </button>
      )}
      {onDownload && (
        <button
          type="button"
          title={downloadOff || `${EXTRA_LABEL}\n${dlLabel} (full quality)`}
          onClick={onDownload}
          disabled={!!downloadOff}
          className={chip}
        >
          {dlLabel}
        </button>
      )}
      {onDownload && downloadOff && (
        <span data-testid="download-off" className="text-xs text-fg-dim">{downloadOff}</span>
      )}
      {canRemove && onDelete && (
        <button
          type="button"
          title="Remove selected from vault"
          onClick={onDelete}
          disabled={!!busy}
          className="px-2.5 py-1 rounded-md text-xs border border-err/50 bg-err/10 text-err hover:bg-err/20 disabled:opacity-50 disabled:cursor-not-allowed"
        >
          Delete
        </button>
      )}
      <button type="button" onClick={onNewFolder} disabled={!!busy} title={EXTRA_LABEL} className={chip}>
        + New OF folder with these
      </button>
      <button
        type="button"
        onClick={onDescribe}
        disabled={!!busy || capped}
        title={capped ? `${EXTRA_LABEL}\n${capReason}` : EXTRA_LABEL}
        className="px-2.5 py-1 rounded-md text-xs border border-ok/50 bg-ok/10 text-ok hover:bg-ok/20 disabled:opacity-50"
      >
        {capped ? "Daily AI cap reached" : "Describe selected"}
      </button>
      {busy && <span className="text-xs text-fg-dim">{busy}</span>}
      <button type="button" onClick={onClear} title={EXTRA_LABEL} className="px-2 py-1 rounded-md text-xs text-fg-dim hover:text-fg">
        Clear
      </button>
    </div>
  );
}

export function VaultDeleteButton({
  media,
  accountId,
  onDeleted,
}: {
  media: VaultMedia;
  accountId: string;
  onDeleted: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  async function doDelete() {
    setBusy(true);
    setErr("");
    try {
      await hideVaultItem(accountId, media.id);
      onDeleted();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "remove failed");
      setBusy(false);
    }
  }

  if (!confirming) {
    return (
      <button
        type="button"
        onClick={() => setConfirming(true)}
        className="px-3 py-1.5 rounded-md text-sm border border-err/50 bg-err/10 text-err hover:bg-err/20"
      >
        Remove from vault
      </button>
    );
  }
  return (
    <div className="w-full rounded-md border border-err/50 bg-err/10 p-2.5 space-y-2">
      <div className="text-xs text-err leading-snug">
        Remove <b>#{media.id}</b> from the OnlyFans vault? This uses OF&rsquo;s own
        “Remove from vault”, so it is <b>hidden, not destroyed</b> — already-sent
        PPVs and live posts keep working. <b>OnlyFans offers no undo.</b>
      </div>
      {err && <div className="text-xs text-err">{err}</div>}
      <div className="flex gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={doDelete}
          className="flex-1 px-3 py-1.5 rounded-md text-sm border border-err/60 bg-err/20 text-err hover:bg-err/30 disabled:opacity-50"
        >
          {busy ? "Removing…" : "Yes, remove"}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => setConfirming(false)}
          className="px-3 py-1.5 rounded-md text-sm border border-border hover:bg-bg-elev-1 disabled:opacity-50"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
