"use client";


import { useEffect, useReducer, useRef, useState } from "react";
import { CheckCircle2, Download, Upload, TriangleAlert } from "lucide-react";

import { IfButton, IfModal } from "@/components/ui/infloww";
import { useCopySavedReplies, useImportSavedReplies, type SavedReplyCopyResult } from "@/hooks/useSavedReplies";
import { copyOutcome, creatorList } from "@/lib/cellWrites";
import {
  buildPayload, canSubmit, copyDialogInit, copyDialogReducer, isFull, MAX_SOURCES,
} from "@/components/growth/copyDialogState";
import { creatorName, knownCreatorName } from "@/components/growth/ScriptsParts";
import { cellMode } from "@/lib/cellFlag";
import { controlCell, currentCellMap, refreshCellMap } from "@/lib/cellMap";
import { templateHrefFor, templateLinkInit, templateLinkReducer } from "@/components/growth/excelTemplateLink";
import type { AccountMeta } from "@/lib/relay";

const TEMPLATE = "/admin/saved-replies/import-template";

export function ExcelImportDialog({ accountId, onClose }: { accountId: string | null; onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [link, dispatchLink] = useReducer(
    templateLinkReducer,
    null,
    () => templateLinkInit(cellMode() && !accountId ? (currentCellMap()?.control ?? null) : null),
  );
  const input = useRef<HTMLInputElement>(null);
  const upload = useImportSavedReplies(accountId);
  const result = upload.data;

  useEffect(() => {
    if (!cellMode() || accountId || link.status !== "loading") return;
    let live = true;
    const lookup = link.attempt > 0 ? refreshCellMap(true).then((m) => m.control ?? null) : controlCell();
    void lookup
      .then((c) => { if (live) dispatchLink({ type: "resolved", cell: c }); })
      .catch(() => { if (live) dispatchLink({ type: "failed" }); });
    return () => { live = false; };
  }, [accountId, link.status, link.attempt]);

  const templateHref = templateHrefFor(TEMPLATE, cellMode(), accountId, link);

  if (result) {
    return (
      <IfModal title="Import successful" onClose={onClose} footer={<IfButton onClick={onClose}>Close</IfButton>}>
        <div className="flex flex-col items-center text-center">
          <CheckCircle2 className="mb-2 h-[42px] w-[42px] text-ok" aria-hidden />
          <p className="text-fg-dim">
            You&apos;ve imported a total of {result.total} data items. Of these,{" "}
            <span className="text-ok">{result.success_count}</span> were successful and{" "}
            <span className="text-err">{result.fail_count}</span> failed.
          </p>
        </div>
        {result.failed.length > 0 && (
          <ul aria-label="Failed data" className="mt-3 max-h-48 space-y-0.5 overflow-y-auto rounded-md border border-border p-2 text-xs">
            {result.failed.map((f) => (
              <li key={`${f.sheet}:${f.row}`}>
                <span className="text-fg-dim">{f.sheet}, row {f.row}:</span>{" "}
                <span className="font-medium">{f.name || "(no name)"}</span>{" "}
                <span className="text-fg-dim">— {f.reason}</span>
              </li>
            ))}
          </ul>
        )}
      </IfModal>
    );
  }

  return (
    <IfModal
      title="Import scripts from Excel"
      closable={!upload.isPending}
      onClose={onClose}
      footer={<>
        <IfButton onClick={onClose} disabled={upload.isPending}>Cancel</IfButton>
        <IfButton variant="primary" disabled={!file || !accountId || upload.isPending}
          onClick={() => file && accountId && upload.mutate(file)}>
          {upload.isPending ? "Importing…" : "Import"}
        </IfButton>
      </>}
    >
      <p className="mb-2">Step1: Download the script template and fill in the data:</p>
      {templateHref ? (
        <a href={templateHref} download="Script Templates.xlsx"
          className="mb-1 inline-flex items-center gap-2 text-accent hover:opacity-90">
          <Download size={18} aria-hidden />Script templates.xlsx
        </a>
      ) : link.status === "error" ? (
        <div role="alert" className="mb-1 inline-flex items-center gap-2 text-xs text-err">
          <span>Could not resolve template download link.</span>
          <button type="button" onClick={() => dispatchLink({ type: "retry" })} className="underline">Retry</button>
        </div>
      ) : (
        <span className="mb-1 inline-flex items-center gap-2 text-fg-dim">
          <Download size={18} aria-hidden />Preparing template link…
        </span>
      )}
      <p className="mb-4 text-xs text-fg-dim">
        Each sheet is a tag. Row 1 names the columns: name (up to 64 characters), text (up to 1000) and note (up to
        246). At most 1000 scripts a sheet; a name the Creator already has is skipped.
      </p>
      <p className="mb-2">Step2: Upload the Excel file below (.xlsx only):</p>
      <button
        type="button"
        onClick={() => input.current?.click()}
        className="flex w-full flex-col items-center justify-center gap-1 rounded-lg border border-dashed border-border py-6 text-accent hover:border-accent"
      >
        <Upload size={24} aria-hidden />
        <span className="w-[95%] truncate text-center">{file ? file.name : "Select"}</span>
      </button>
      <input
        ref={input}
        type="file"
        hidden
        aria-label="Excel file"
        accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        onChange={(e) => {
          setFile(e.target.files?.[0] ?? null);
          upload.reset();
        }}
      />
      {upload.isError && <p role="alert" className="mt-2 text-xs text-err">Import failed: {upload.error.message}</p>}
    </IfModal>
  );
}

// Media stays on its own account, so a copied script arrives without it.
export function CopyScriptsDialog({
  mode, accountId, accounts, ids, onClose, onCopied,
}: {
  mode: "import" | "share";
  accountId: string | null;
  accounts: AccountMeta[];
  ids?: number[];
  onClose: () => void;
  onCopied?: () => void;
}) {
  const [state, dispatch] = useReducer(copyDialogReducer, mode, copyDialogInit);
  const { picked, allCreators } = state;
  const copy = useCopySavedReplies();
  const others = accounts.filter((a) => a.id !== accountId);
  const importing = state.mode === "import";
  const full = isFull(state);

  const submit = () => {
    if (!accountId || !canSubmit(state)) return;
    copy.mutate(buildPayload(state, { accountId, ids }), { onSuccess: () => onCopied?.() });
  };

  if (copy.data) {
    const outcome = copyOutcome(copy.data.cells);
    const title = outcome === "failed" ? "Copy failed" : outcome === "partial" ? "Copy partially completed"
      : importing ? "Import successful" : "Shared";
    return (
      <IfModal title={title} onClose={onClose}
        footer={<IfButton onClick={onClose}>Close</IfButton>}>
        <CopySummary result={copy.data} nameOf={(id) => knownCreatorName(accounts.find((a) => a.id === id))} />
      </IfModal>
    );
  }

  return (
    <IfModal
      title={importing ? "Import scripts from other creators" : "Share script with other Creators"}
      width={480}
      closable={!copy.isPending}
      onClose={onClose}
      footer={<>
        <IfButton onClick={onClose} disabled={copy.isPending}>Cancel</IfButton>
        <IfButton variant="primary" disabled={!canSubmit(state) || copy.isPending} onClick={submit}>
          {copy.isPending ? "Copying…" : "Confirm"}
        </IfButton>
      </>}
    >
      <p className="mb-2 text-fg-dim">
        {importing
          ? `Up to ${MAX_SOURCES} creators can be selected.`
          : ids
            ? `${ids.length} script${ids.length === 1 ? "" : "s"} to share.`
            : "Every script of this Creator is shared."}
        {" "}Media is not copied between Creators; a sequence is copied whole, and a script name or sequence the
        Creator already has is skipped.
      </p>
      {/* Re-sharing is a no-op (names the Creator already holds are skipped), so Confirm is the only guard a repeat needs. */}
      {!importing && (
        <label className="mb-2 flex items-center gap-2">
          <input
            type="checkbox"
            className="accent-accent"
            checked={allCreators}
            disabled={copy.isPending}
            onChange={(e) => dispatch({ type: "toggleAll", on: e.target.checked })}
          />
          <span>Share to all creators{others.length > 0 && ` (${others.length})`}</span>
        </label>
      )}
      {others.length === 0 ? (
        <p className="text-fg-dim">No other Creator.</p>
      ) : (
        <ul aria-label="Creators" className={allCreators ? "max-h-64 space-y-1 overflow-y-auto opacity-50" : "max-h-64 space-y-1 overflow-y-auto"}>
          {others.map((a) => {
            const on = picked.includes(a.id);
            return (
              <li key={a.id}>
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    className="accent-accent"
                    checked={on}
                    disabled={allCreators || copy.isPending || (!on && full)}
                    onChange={(e) => dispatch({ type: "toggle", id: a.id, on: e.target.checked })}
                  />
                  <span className="truncate">{creatorName(a)}</span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
      {copy.isError && <p role="alert" className="mt-2 text-xs text-err">{copy.error.message}</p>}
    </IfModal>
  );
}

export function CopySummary({ result, nameOf = () => undefined }: { result: SavedReplyCopyResult; nameOf?: (id: string) => string | undefined }) {
  const outcome = copyOutcome(result.cells);
  return (
    <div className="flex flex-col items-center text-center">
      {outcome === "success" ? <CheckCircle2 className="mb-2 h-[42px] w-[42px] text-ok" aria-hidden />
        : <TriangleAlert className="mb-2 h-[42px] w-[42px] text-err" aria-hidden />}
      <p className="text-fg-dim">
        <span className={outcome === "success" ? "text-ok" : undefined}>{result.copied}</span> script{result.copied === 1 ? "" : "s"} copied
        {result.skipped > 0 && <>, {result.skipped} skipped (the name or sequence was already there)</>}.
      </p>
      {result.media_dropped > 0 && (
        <p className="mt-1 text-xs text-fg-dim">
          {`${result.media_dropped} arrived without their media: add it from the Creator's own vault.`}
        </p>
      )}
      {result.cells && (
        <ul aria-label="Copy result per Cell" className="mt-2 space-y-1 text-xs">
          {result.cells.map((c) => (
            <li key={c.cell ?? ""} className={c.copied === null ? "text-err" : "text-fg-dim"}>
              {creatorList(c.accounts, nameOf, c.cell)}:{" "}
              {c.copied === null ? c.failure : `${c.copied} copied`}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
