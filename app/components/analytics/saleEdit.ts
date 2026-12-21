import type { AttributeTo } from "@/lib/batchAttribute";
import { errorOutcome, failureText, mergeOutcomes, retryableUnconfirmed, type CellOutcome } from "@/lib/clockReassign";

export interface SaleWrite { employeeId: AttributeTo; attributed?: number | null }
export interface SaleEdit { open: boolean; choice: string; outcome: CellOutcome | null; held: SaleWrite | null }
export type SaleEditAction =
  | { type: "open" } | { type: "choose"; choice: string } | { type: "cancel" } | { type: "saved" }
  | { type: "failed"; error: unknown; accountId: string; write: SaleWrite };

export const INITIAL_SALE_EDIT: SaleEdit = { open: false, choice: "", outcome: null, held: null };

export const saleWrite = (state: SaleEdit, employeeId: AttributeTo, attributed: number | null | undefined): SaleWrite =>
  state.held && state.held.employeeId === employeeId ? state.held : { employeeId, attributed };

export function saleEditReducer(state: SaleEdit, action: SaleEditAction): SaleEdit {
  switch (action.type) {
    case "open": return state.outcome?.ok === false && state.outcome.unknown ? { ...state, open: true, choice: "" } : { ...INITIAL_SALE_EDIT, open: true };
    case "choose": return { ...state, choice: action.choice };
    case "cancel": return { ...state, open: false };
    case "saved": return INITIAL_SALE_EDIT;
    case "failed": {
      const [outcome] = mergeOutcomes(state.outcome ? [state.outcome] : [], [errorOutcome(action.error, action.accountId)]);
      return { ...state, outcome, held: retryableUnconfirmed(outcome) ? action.write : null };
    }
  }
}

export function saleError(state: SaleEdit): string | null {
  const c = state.outcome;
  if (!c || c.ok) return null;
  const text = failureText(c);
  return `${text[0].toUpperCase()}${text.slice(1)}.`;
}
