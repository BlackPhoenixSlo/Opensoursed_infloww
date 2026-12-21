import type { AttributeTo, BatchAttributeResp, BatchRetryScope } from "@/lib/batchAttribute";
import { failedAccounts, nextReassignRound, reassignText, type ReassignRound, type SalesWindow } from "@/lib/clockReassign";
import type { ClockEvent } from "@/lib/shiftsClock";

type RecordMode = "edit" | "reassign" | null;
interface Reassigned extends ReassignRound { window?: SalesWindow; shift: string }
interface RecordState { mode: RecordMode; busy: boolean; error: string | null; reassigned: Reassigned | null }
type RecordAction =
  | { type: "mode"; mode: RecordMode }
  | { type: "reassigned"; employeeId: AttributeTo; result: BatchAttributeResp; retry: boolean; shift: string }
  | { type: "deleting" }
  | { type: "deleted"; error: string | null };

export const INITIAL_RECORD: RecordState = { mode: null, busy: false, error: null, reassigned: null };

export function recordReducer(state: RecordState, action: RecordAction): RecordState {
  switch (action.type) {
    case "mode": return { ...state, mode: action.mode };
    case "reassigned": {
      const prev = action.retry ? state.reassigned : null;
      const { result } = action;
      return {
        ...state, mode: null, error: null,
        reassigned: { ...nextReassignRound(prev, action.employeeId, result), window: result.window ?? prev?.window, shift: action.shift },
      };
    }
    case "deleting": return { ...state, busy: true, error: null, reassigned: null };
    case "deleted": return { ...state, busy: false, error: action.error };
  }
}

export function recordText(state: RecordState, creatorName: (id: string) => string | null | undefined) {
  const text = reassignText(state.reassigned, creatorName);
  return { note: text.note, error: state.error ?? text.error };
}

export const shiftKey = (r: Pick<ClockEvent, "employee_id" | "account_id" | "in_utc" | "out_utc">): string =>
  JSON.stringify([r.employee_id, r.account_id, r.in_utc, r.out_utc]);

export function recordRetry(state: RecordState, shift: string): { employeeId: AttributeTo; scope: BatchRetryScope } | null {
  const r = state.reassigned;
  const accountIds = failedAccounts(r?.cells);
  if (!r?.window || r.shift !== shift || !accountIds.length) return null;
  return { employeeId: r.employeeId, scope: { window: r.window, accountIds } };
}

export function canReassignSales(sales: number, inCells: boolean): boolean {
  return sales !== 0 || inCells;
}

type RecordsView = { show: "loading" } | { show: "error"; error: string } | { show: "rows"; stale: string | null };

export function recordsView(q: { isLoading: boolean; isError: boolean; data: unknown; error: Error | null }): RecordsView {
  const error = q.isError ? (q.error?.message ?? "unknown error") : null;
  if (q.data !== undefined) return { show: "rows", stale: error };
  if (error !== null) return { show: "error", error };
  return { show: "loading" };
}
