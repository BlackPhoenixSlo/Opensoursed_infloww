"use client";


import { useReducer, useState } from "react";
import { useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import ReassignOptions, { attributeTo } from "@/components/analytics/ReassignOptions";
import { RecordEditor, clockStamp } from "@/components/stats/ClockRecordsModal";
import { EmptyState, IF_TABLE } from "@/components/ui/infloww";
import { useBatchAttribute } from "@/hooks/useStats";
import type { AttributeTo, BatchRetryScope } from "@/lib/batchAttribute";
import { cellMode } from "@/lib/cellFlag";
import { canReassignSales, INITIAL_RECORD, recordReducer, recordRetry, recordsView, recordText, shiftKey } from "./shiftRecordRow";
import { fmtCents, otherSubtotals } from "@/lib/format";
import { deleteClockEvent, fmtHours, RECORDED_EARNINGS_TIP, type ShiftRecord } from "@/lib/shifts";
import { cn } from "@/lib/utils";
import { ifConfirm } from "@/components/ui/ifConfirm";

const LINK = "text-xs text-fg-dim hover:text-fg underline disabled:opacity-50";
const SELECT = "bg-bg border border-border rounded-lg px-2 py-1 text-xs text-fg";
const DELETE_CONFIRM = "Delete this shift record? Its time leaves the Shift history and Employee reports.";

export interface RecordNames {
  employee: (id: number | null) => string;
  creator: (id: string | null) => string;
}

export const recordHeads = (tz: string) => [
  "Employee", "Creator", `Clock in (${tz})`, `Clock out (${tz})`, "Worked hours", "Sales", "Recorded earnings",
];

export const recordCells = (r: ShiftRecord, tz: string, names: RecordNames, money: (cents: number) => string = fmtCents) => [
  names.employee(r.employee_id), names.creator(r.account_id), clockStamp(r.in_utc, tz),
  r.out_utc ? clockStamp(r.out_utc, tz) : "Clocked in", r.minutes == null ? "-" : fmtHours(r.minutes), r.sales,
  [money(r.sales_cents), otherSubtotals(r.subtotals)].filter(Boolean).join(" · "),
];

export default function ShiftRecords({ records, tz, names, employees }: {
  records: UseQueryResult<{ records: ShiftRecord[] }>;
  tz: string;
  names: RecordNames;
  employees: { id: number; label: string }[];
}) {
  const rows = records.data?.records ?? [];
  const heads = [...recordHeads(tz), "Action"];
  const view = recordsView(records);
  if (view.show === "error") {
    return (
      <EmptyState kind="error" className="min-h-[200px]" onRetry={() => void records.refetch()}
        text={`Couldn't load the Shift records: ${view.error}`} />
    );
  }
  if (view.show === "loading") return <p className="text-fg-dim">Loading…</p>;
  return (
    <div className="mb-[60px] overflow-x-auto">
      {view.stale && (
        <p className="mb-2 rounded border border-err/40 bg-err/10 px-3 py-2 text-xs" role="alert">
          Couldn&apos;t refresh the Shift records, showing the last ones loaded: {view.stale}{" "}
          <button type="button" className={LINK} onClick={() => void records.refetch()}>Retry</button>
        </p>
      )}
      <table className={cn(IF_TABLE.table, "min-w-[960px]")} aria-label="Shift records">
        <thead>
          <tr>
            {heads.map((h) => (
              <th key={h} title={h === "Recorded earnings" ? RECORDED_EARNINGS_TIP : undefined}
                className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => <RecordRow key={r.clock_event_id} record={r} tz={tz} names={names} employees={employees} />)}
        </tbody>
      </table>
      {rows.length === 0 && <EmptyState size="sm" text="No shift records this week" className="border-b border-border" />}
    </div>
  );
}

function RecordRow({ record: r, tz, names, employees }: {
  record: ShiftRecord; tz: string; names: RecordNames; employees: { id: number; label: string }[];
}) {
  const queryClient = useQueryClient();
  const [state, dispatch] = useReducer(recordReducer, INITIAL_RECORD);
  const { mode, busy } = state;
  const { note, error } = recordText(state, names.creator);
  const shift = shiftKey(r);
  const retry = recordRetry(state, shift);
  const batch = useBatchAttribute();
  const save = (employeeId: AttributeTo, scope?: BatchRetryScope) => batch.mutate(
    { employeeId, clockEventId: r.clock_event_id, retry: scope },
    { onSuccess: (result) => dispatch({ type: "reassigned", employeeId, result, retry: !!scope, shift }) },
  );
  const writing = busy || batch.isPending;

  const remove = async () => {
    if (!(await ifConfirm(DELETE_CONFIRM, { danger: true }))) return;
    dispatch({ type: "deleting" });
    let failure = null;
    try {
      await deleteClockEvent(r.clock_event_id);
      await queryClient.invalidateQueries({ queryKey: ["shifts"] });
    } catch (e) {
      failure = e instanceof Error ? e.message : "Couldn't delete the record.";
    } finally {
      dispatch({ type: "deleted", error: failure });
    }
  };

  return (
    <tr className={IF_TABLE.row}>
      {recordCells(r, tz, names).map((c, i) => (
        <td key={i} className={cn(IF_TABLE.td, i > 1 && "tabular-nums")}>{c}</td>
      ))}
      <td className={IF_TABLE.td}>
        {mode === "edit" ? (
          <RecordEditor record={r} tz={tz} closing={false} onDone={() => dispatch({ type: "mode", mode: null })} />
        ) : mode === "reassign" ? (
          <ReassignSales employees={employees} pending={batch.isPending}
            onSave={(employeeId) => save(employeeId)} onCancel={() => dispatch({ type: "mode", mode: null })} />
        ) : (
          <div className="flex flex-wrap gap-3">
            <button type="button" className={LINK} onClick={() => dispatch({ type: "mode", mode: "edit" })} disabled={writing}>Edit</button>
            <button type="button" className={LINK} onClick={() => void remove()} disabled={writing}>Delete</button>
            <button type="button" className={LINK} onClick={() => dispatch({ type: "mode", mode: "reassign" })} disabled={writing || !canReassignSales(r.sales, cellMode())}>
              Reassign sales
            </button>
          </div>
        )}
        {error && <p className="text-xs text-err" role="alert">{error}</p>}
        {retry && mode === null && (
          <button type="button" className={LINK} onClick={() => save(retry.employeeId, retry.scope)} disabled={writing}>
            Retry failed Creators
          </button>
        )}
        {batch.isError && <p className="text-xs text-err" role="alert">{batch.error.message}</p>}
        {note && <p className="text-xs text-fg-dim" role="status">{note}</p>}
      </td>
    </tr>
  );
}

function ReassignSales({ employees, pending, onSave, onCancel }: {
  employees: { id: number; label: string }[]; pending: boolean;
  onSave: (employeeId: AttributeTo) => void; onCancel: () => void;
}) {
  const [choice, setChoice] = useState("");
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <select aria-label="Reassign sales to" value={choice} onChange={(e) => setChoice(e.target.value)} className={SELECT}
        disabled={pending}>
        <ReassignOptions employees={employees} />
      </select>
      <button type="button" className={LINK} disabled={!choice || pending} onClick={() => onSave(attributeTo(choice))}>
        Save
      </button>
      <button type="button" className={LINK} onClick={onCancel} disabled={pending}>Cancel</button>
    </div>
  );
}
