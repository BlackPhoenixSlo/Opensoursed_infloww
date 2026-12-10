"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo } from "react";

import { useAccounts } from "@/hooks/useAccounts";
import { cellMode } from "@/lib/cellFlag";
import { downKey, onCellsUp, retryDownCells, useDownCells, type DownCell } from "@/lib/cellMap";
import { CHIP_TEXT } from "@/lib/cellUpdating";
import { cn } from "@/lib/utils";

export const CELL_DOWN = "Cell down";

export default function CellDownNote({ totals = false, className }: { totals?: boolean; className?: string }) {
  const down = useDownCells();
  const qc = useQueryClient();
  const on = cellMode();
  useEffect(() => (on ? onCellsUp(() => void qc.invalidateQueries()) : undefined), [on, qc]);
  return on && down.length > 0 ? <Note down={down} totals={totals} className={className} /> : null;
}

function Note({ down, totals, className }: { down: readonly DownCell[]; totals: boolean; className?: string }) {
  const accounts = useAccounts().data?.accounts;
  const names = useMemo(() => new Map((accounts ?? []).map((a) => [downKey(a.platform, a.id), a.nickname || a.id])), [accounts]);
  const cells = down.map((d) => `Cell ${d.cell}`).join(", ");
  return (
    <div role="status" data-cells-down={down.map((d) => d.cell).join(",")}
      className={cn("flex flex-wrap items-center gap-2 rounded-md border border-border bg-bg-elev-1 px-3 py-2 text-xs text-fg-dim", className)}>
      <span className="font-medium text-warn">{totals ? `Totals exclude ${cells} (${CELL_DOWN})` : `${cells}: ${CELL_DOWN}`}</span>
      {down.flatMap((d) => d.accounts.map((a) => (
        <span key={`${d.cell}|${downKey(a.platform, a.account_id)}`} data-cell-down={a.account_id}
          className="rounded-full bg-warn/15 px-2 py-0.5 text-warn">
          {names.get(downKey(a.platform, a.account_id)) ?? a.account_id} · {CHIP_TEXT}
        </span>
      )))}
      <button type="button" onClick={retryDownCells}
        className="ml-auto rounded border border-border px-2 py-0.5 text-fg hover:bg-bg-elev-2">
        Retry
      </button>
    </div>
  );
}
