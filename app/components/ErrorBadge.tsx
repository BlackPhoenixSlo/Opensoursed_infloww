"use client";


import { useCallback, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { POPUP_Z, useFixedAnchor, useHydrated, usePopupDismiss, usePortalOwner } from "@/hooks/usePopupDismiss";

import { ssePoll } from "@/lib/events";
import { perRelay } from "@/lib/cellMap";
import { relay } from "@/lib/relay";
import { mergeErrors, settleAll, type Merged, type Tagged } from "@/lib/relayParts";
import { MissingCells } from "@/components/ui/MissingCells";
import { fmtRelTime, cn } from "@/lib/utils";
import { useDeferredMount } from "@/hooks/useDeferredMount";
import { BELOW_LG } from "@/hooks/useIsDesktop";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { HEADER_TILE } from "@/components/shell/headerTile";
import { useOptionalUser } from "@/contexts/UserContext";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { isChatterOnly } from "@/lib/session";

interface ErrorRow {
  id: number;
  occurred_at: string;
  source: string;
  kind: string;
  message: string;
  stack: string | null;
  url: string | null;
}

interface ErrorListResp {
  count: number;
  since_hours: number;
  list: ErrorRow[];
}

type MergedErrors = Merged<{ count: number; since_hours: number; list: Tagged<ErrorRow>[] }>;

export function useRecentErrors(enabled = true) {
  // The Top bar defers the first read ~1s so it doesn't compete with the chat-list fetch for relay threads on cold load.
  const q = useQuery<MergedErrors>({
    queryKey: ["app-errors", "recent"],
    queryFn: async ({ signal }) => mergeErrors(
      await perRelay((cellId, s) => relay.get<ErrorListResp>("/admin/errors?since_hours=24&limit=50", { cellId }, s), { signal })),
    enabled,
    refetchInterval: ssePoll(15 * 60_000, 5 * 60_000),
    refetchOnWindowFocus: false,
    staleTime: 30_000,
  });
  return { q, count: q.data?.value.count ?? 0, missing: q.data?.missing ?? [] };
}

export function ErrorPanel({ className, onCleared }: { className?: string; onCleared?: () => void }) {
  const qc = useQueryClient();
  const { q, count, missing } = useRecentErrors();
  const unavailable = q.isError && !q.data;
  const chatterOnly = isChatterOnly(useOptionalUser()?.user, useOptionalChatter()?.chatter);
  const clear = useMutation({
    mutationFn: async () => settleAll(
      await perRelay((cellId) => relay.delete<{ ok: boolean; deleted: number }>("/admin/errors?since_hours=24", { cellId }), { timeoutMs: null })),
    onSuccess: () => {
      qc.setQueryData<MergedErrors>(["app-errors", "recent"], (prev) =>
        prev ? { ...prev, value: { ...prev.value, count: 0, list: [] } } : prev,
      );
      qc.invalidateQueries({ queryKey: ["app-errors", "recent"] });
    },
    onError: () => qc.invalidateQueries({ queryKey: ["app-errors", "recent"] }),
  });
  return (
    <div className={cn("bg-panel border border-border rounded-lg shadow-xl flex flex-col", className)}>
      <header className="px-3 py-2 border-b border-border flex items-center justify-between gap-2">
        <div className="text-sm font-semibold">Recent errors</div>
        <div className="flex items-center gap-2">
          {q.data && (
            <span className="text-[11px] text-fg-dim">
              {count}{missing.length > 0 ? "+" : ""} in {q.data.value.since_hours}h
            </span>
          )}
          {count > 0 && !chatterOnly && (
            <button
              type="button"
              onClick={() => clear.mutate(undefined, { onSuccess: () => onCleared?.() })}
              disabled={clear.isPending}
              className="text-[11px] px-2 py-0.5 rounded border border-border bg-bg-elev-1 hover:bg-bg-elev-2 text-fg-dim hover:text-fg disabled:opacity-50"
              title="Dismiss all errors from the last 24h"
            >
              {clear.isPending ? "Clearing…" : "Clear"}
            </button>
          )}
        </div>
      </header>
      <MissingCells cells={missing} className="px-3 py-1.5 border-b border-border" />
      <div className="flex-1 overflow-y-auto">
        {q.isLoading && (
          <div className="p-3 text-xs text-fg-dim">Loading…</div>
        )}
        {unavailable && <div className="p-3 text-xs text-fg-dim">Recent errors unavailable.</div>}
        {q.isSuccess && missing.length === 0 && count === 0 && (
          <div className="p-3 text-xs text-fg-dim">No errors. 🎉</div>
        )}
        {q.data?.value.list.map((row) => (
          <ErrorEntry key={`${row.cell ?? ""}:${row.id}`} row={row} />
        ))}
      </div>
    </div>
  );
}

export function ErrorBadge() {
  const [open, setOpen] = useState(false);
  const hydrated = useHydrated();
  const popRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const close = useCallback(() => setOpen(false), []);
  const ready = useDeferredMount(1000);
  const narrow = useMediaQuery(BELOW_LG);
  const { q, count, missing } = useRecentErrors(ready && !narrow);
  const partial = missing.length > 0;
  const title = q.isError && !q.data ? "Recent errors unavailable"
    : `${count} error${count === 1 ? "" : "s"} in last 24h${partial ? ` (missing Cells: ${missing.join(", ")})` : ""}`;

  usePopupDismiss(popRef, open, close, { extraRefs: [panelRef] });
  usePortalOwner(panelRef, popRef, open);
  const pos = useFixedAnchor(popRef, open);

  const panel = open && pos ? (
    <div ref={panelRef} style={pos} className={cn("fixed w-[420px] max-w-[calc(100vw-16px)] max-h-[60vh]", POPUP_Z)}>
      <ErrorPanel className="max-h-[60vh]" onCleared={close} />
    </div>
  ) : null;

  return (
    <div className="relative hidden lg:block shrink-0" ref={popRef}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className={cn(
          HEADER_TILE,
          "px-2 gap-1 text-sm",
          count > 0 ? "bg-err/15 text-err hover:bg-err/25 hover:text-err" : "text-fg-dim hover:text-fg",
        )}
        title={title}
        aria-label="Recent errors"
        aria-expanded={open}
      >
        <span aria-hidden>🐞</span>
        {(count > 0 || partial) && <span className="text-[11px] font-semibold tabular-nums">{count}{partial ? "+" : ""}</span>}
      </button>
      {panel && (hydrated ? createPortal(panel, document.body) : panel)}
    </div>
  );
}

function ErrorEntry({ row }: { row: Tagged<ErrorRow> }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="border-b border-border/60 px-3 py-2 text-xs">
      <div className="flex items-baseline gap-2">
        <span
          className={cn(
            "text-[10px] uppercase font-semibold tracking-wide px-1.5 py-0.5 rounded",
            row.source === "server" ? "bg-warn/15 text-warn" : "bg-err/15 text-err",
          )}
        >
          {row.source}
        </span>
        <span className="text-fg-dim text-[10px]">{row.kind}</span>
        {row.cell && <span data-testid="error-cell" className="text-fg-dim text-[10px]">Cell {row.cell}</span>}
        <span className="text-fg-dim text-[10px] ml-auto">
          {fmtRelTime(row.occurred_at)}
        </span>
      </div>
      <div className="mt-1 break-words text-fg">{row.message}</div>
      {row.url && (
        <div className="mt-0.5 text-[10px] text-fg-dim break-all">{row.url}</div>
      )}
      {row.stack && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="mt-1 text-[10px] text-fg-dim hover:text-fg underline underline-offset-2"
        >
          {expanded ? "Hide stack" : "Show stack"}
        </button>
      )}
      {expanded && row.stack && (
        <pre className="mt-1 text-[10px] text-fg-dim bg-bg-elev-1 border border-border rounded p-1.5 overflow-auto max-h-40">
          {row.stack}
        </pre>
      )}
    </div>
  );
}
