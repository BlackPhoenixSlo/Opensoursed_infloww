import type { AttributeTo, BatchAttributeResp, SaleRef } from "@/hooks/useStats";
import { failedAccounts, mergeOutcomes, reassignResult, type CellOutcome } from "@/lib/clockReassign";

export interface BatchRetry { employeeId: AttributeTo; skipped: number; cells: CellOutcome[] }
export interface PickState { query: string; ids: SaleRef[]; retry: BatchRetry | null; busy: boolean }
export type PickAction =
  | { type: "select"; query: string; ids: SaleRef[] }
  | { type: "submit" }
  | { type: "failed" }
  | { type: "saved"; query: string; employeeId: AttributeTo; sales: SaleRef[]; result: BatchAttributeResp };

export const INITIAL_PICK: PickState = { query: "", ids: [], retry: null, busy: false };

export function pickReducer(state: PickState, action: PickAction): PickState {
  switch (action.type) {
    case "select": return state.busy ? state : { query: action.query, ids: action.ids, retry: null, busy: false };
    case "submit": return { ...state, busy: true };
    case "failed": return { ...state, busy: false };
    case "saved": {
      const prev = state.query === action.query ? state.retry : null;
      const cells = mergeOutcomes(prev?.cells, action.result.cells);
      const open = new Map(cells.map((c) => [c.accountId, c]));
      const ids = (prev ? state.ids : action.sales).filter((s) => {
        const c = open.get(s.accountId);
        return !!c && !c.ok && (c.superseded?.includes(s.txId) ?? true);
      });
      if (!ids.length) return { query: action.query, ids: [], retry: null, busy: false };
      return {
        query: action.query,
        ids,
        busy: false,
        retry: { employeeId: action.employeeId, skipped: (prev?.skipped ?? 0) + action.result.skipped_split, cells },
      };
    }
  }
}

export function pickedNow(state: PickState, query: string): { ids: SaleRef[]; retry: BatchRetry | null; busy: boolean } {
  return state.query === query ? state : { ids: [], retry: null, busy: state.busy };
}

export const canRetry = (retry: BatchRetry | null): boolean => failedAccounts(retry?.cells).length > 0;

export function batchSubmit(
  retry: BatchRetry | null, chosen: AttributeTo | undefined, sales: SaleRef[],
): { employeeId: AttributeTo; sales: SaleRef[] } | null {
  if (retry) {
    const failed = new Set(failedAccounts(retry.cells));
    const again = sales.filter((s) => failed.has(s.accountId));
    return again.length ? { employeeId: retry.employeeId, sales: again } : null;
  }
  if (!sales.length) return null;
  return chosen === undefined ? null : { employeeId: chosen, sales };
}

export function retryText(retry: BatchRetry | null, creatorName: (id: string) => string | null | undefined) {
  return retry ? reassignResult(retry.skipped, retry.cells, creatorName) : { note: null, error: null };
}
