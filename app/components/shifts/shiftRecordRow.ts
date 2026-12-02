import { reassignResult, type CellOutcome } from "@/lib/clockReassign";

type RecordMode = "edit" | "reassign" | null;
type RecordState = ReturnType<typeof reassignResult> & { mode: RecordMode; busy: boolean };
type RecordAction =
  | { type: "mode"; mode: RecordMode }
  | { type: "reassigned"; skipped: number; cells?: CellOutcome[] }
  | { type: "deleting" }
  | { type: "deleted"; error: string | null };

export const INITIAL_RECORD: RecordState = { mode: null, busy: false, note: null, error: null };

export function recordReducer(state: RecordState, action: RecordAction): RecordState {
  switch (action.type) {
    case "mode": return { ...state, mode: action.mode };
    case "reassigned": return { ...state, mode: null, ...reassignResult(action.skipped, action.cells) };
    case "deleting": return { ...state, busy: true, error: null };
    case "deleted": return { ...state, busy: false, error: action.error };
  }
}

export function canReassignSales(sales: number, inCells: boolean): boolean {
  return sales !== 0 || inCells;
}
