export type RowUiState<R> = { accountId: string | null; cancelling: R | null; expanded: ReadonlySet<string> };

export type RowUiAction<R> =
  | { type: "creator"; accountId: string | null }
  | { type: "askCancel"; row: R }
  | { type: "closeCancel" }
  | { type: "toggle"; trigger: string };

export const rowUiInit = <R,>(accountId: string | null): RowUiState<R> => ({ accountId, cancelling: null, expanded: new Set() });

export function rowUiReducer<R>(state: RowUiState<R>, action: RowUiAction<R>): RowUiState<R> {
  switch (action.type) {
    case "creator":
      return action.accountId === state.accountId ? state : rowUiInit<R>(action.accountId);
    case "askCancel":
      return { ...state, cancelling: action.row };
    case "closeCancel":
      return state.cancelling ? { ...state, cancelling: null } : state;
    case "toggle": {
      const expanded = new Set(state.expanded);
      if (expanded.has(action.trigger)) expanded.delete(action.trigger);
      else expanded.add(action.trigger);
      return { ...state, expanded };
    }
  }
}
