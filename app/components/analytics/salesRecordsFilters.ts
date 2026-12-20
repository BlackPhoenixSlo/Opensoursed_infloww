export interface SalesFilterState {
  tag: string;
  accountId: string;
  employeeId: string;
  kind: string;
  assigned: string;
}

export type SalesFilterField = keyof SalesFilterState;

export type Action =
  | { type: "set"; field: SalesFilterField; value: string }
  | { type: "showUnassigned"; on: boolean }
  | { type: "reset" };

export const INITIAL_FILTERS: SalesFilterState = { tag: "", accountId: "", employeeId: "", kind: "", assigned: "" };

export function salesFiltersReducer(state: SalesFilterState, action: Action): SalesFilterState {
  switch (action.type) {
    case "set":
      return state[action.field] === action.value ? state : { ...state, [action.field]: action.value };
    case "showUnassigned":
      return { ...state, assigned: action.on ? "" : "assigned" };
    case "reset":
      return INITIAL_FILTERS;
  }
}

type Profiles = Record<string, { tag?: string } | undefined>;

export function visibleAccounts<A extends { id: string }>(state: SalesFilterState, accounts: A[], profiles: Profiles): A[] {
  return state.tag ? accounts.filter((a) => profiles[a.id]?.tag === state.tag) : accounts;
}

export function pickedAccountId(state: SalesFilterState, visible: { id: string }[]): string {
  return state.accountId && visible.some((a) => a.id === state.accountId) ? state.accountId : "";
}

export interface BuiltFilters {
  accountIds: string[];
  employeeId: string;
  kind: string;
  assigned: string;
}

export function buildFilters(state: SalesFilterState, accounts: { id: string }[], profiles: Profiles): BuiltFilters | null {
  const visible = visibleAccounts(state, accounts, profiles);
  if (state.tag && visible.length === 0) return null;
  const picked = pickedAccountId(state, visible);
  const accountIds = picked ? [picked] : state.tag ? visible.map((a) => a.id) : [];
  return { accountIds, employeeId: state.employeeId, kind: state.kind, assigned: state.assigned };
}
