export const SELECTED_SOURCE = "selected";
// The Relay's roster-count TTL (300 s) and half its chat-list TTL (600 s): a longer hide finds counts cold and lists aging.
export const RESUME_WARM_MS = 5 * 60_000;

export interface ViewLeaseState {
  sources: Readonly<Record<string, readonly string[]>>;
  ready: boolean;
  openSent: boolean;
  hidden: boolean;
  hiddenAt: number | null;
  idle: boolean;
  opens: number;
  first: number;
  posting: number | null;
  cached: boolean;
  resume: "shown" | "restored" | null;
}

export type Action =
  | { type: "Hold"; source: string; accountIds: readonly string[] }
  | { type: "Release"; source: string }
  | { type: "Hidden"; at: number }
  | { type: "Shown"; at: number }
  | { type: "Cached"; at: number }
  | { type: "Resumed" }
  | { type: "Idle"; idle: boolean }
  | { type: "Opened" }
  | { type: "Posting"; opens: number }
  | { type: "Posted"; opened: boolean; opens: number }
  | { type: "Failed"; opened: boolean; opens: number };

export type Send = "resume" | "plain";

export interface LeaseBody {
  tab: string;
  account_ids: string[];
  selected: string | null;
  opened: boolean;
}

export const INITIAL_LEASE: ViewLeaseState = {
  sources: {}, ready: false, openSent: false, hidden: false, hiddenAt: null, idle: false, opens: 0, first: 0, posting: null,
  cached: false, resume: null,
};

export function startLease(open: number): ViewLeaseState {
  return { ...INITIAL_LEASE, opens: open, first: open };
}

export function sortedIds(ids: readonly string[], prev?: readonly string[]): readonly string[] {
  const next = [...new Set(ids)].sort();
  return prev && prev.length === next.length && prev.every((x, i) => x === next[i]) ? prev : next;
}

export function viewLeaseReducer(state: ViewLeaseState, action: Action): ViewLeaseState {
  switch (action.type) {
    case "Hold": {
      const prev = state.sources[action.source];
      const ids = sortedIds(action.accountIds, prev);
      return ids === prev ? state : { ...state, sources: { ...state.sources, [action.source]: ids } };
    }
    case "Release": {
      if (!(action.source in state.sources)) return state;
      const rest = { ...state.sources };
      delete rest[action.source];
      return { ...state, sources: rest };
    }
    case "Hidden":
      return state.hidden ? state : { ...state, hidden: true, hiddenAt: action.at, resume: null };
    case "Cached":
      return { ...state, hidden: true, hiddenAt: state.hiddenAt ?? action.at, cached: true, resume: null };
    case "Shown": {
      if (!state.hidden) return state;
      const shown = { ...state, hidden: false, hiddenAt: null, resume: null };
      if (state.resume === "restored" || (!state.cached && state.hiddenAt !== null
          && action.at - state.hiddenAt < RESUME_WARM_MS)) return shown;
      return { ...shown, openSent: false, opens: state.opens + 1, resume: "shown" };
    }
    case "Resumed":
      if (state.cached && state.resume === "shown") return { ...state, cached: false, resume: null };
      return { ...state, cached: false, openSent: false, opens: state.opens + 1, resume: "restored" };
    case "Idle":
      return state.idle === action.idle ? state : { ...state, idle: action.idle };
    case "Opened":
      return state.ready ? state : { ...state, ready: true };
    case "Posting":
      return state.posting === action.opens ? state : { ...state, posting: action.opens };
    case "Posted":
    case "Failed": {
      if (!action.opened) return state;
      const posting = state.posting === action.opens ? null : state.posting;
      const openSent = state.openSent || (action.type === "Posted" && action.opens === state.opens);
      return posting === state.posting && openSent === state.openSent ? state : { ...state, posting, openSent };
    }
  }
}

export function selectedOf(state: ViewLeaseState): string | null {
  return state.sources[SELECTED_SOURCE]?.[0] ?? null;
}

export function union(state: ViewLeaseState): string[] {
  return [...sortedIds(Object.values(state.sources).flat())];
}

export function leases(state: ViewLeaseState): boolean {
  return state.ready && !state.hidden && !state.idle;
}

function opening(state: ViewLeaseState): boolean {
  return !state.openSent && state.posting !== state.opens;
}

export function leaseBody(state: ViewLeaseState, tab: string): LeaseBody {
  const on = leases(state);
  return { tab, account_ids: on ? union(state) : [], selected: on ? selectedOf(state) : null, opened: opening(state) };
}

export function canPost(state: ViewLeaseState): boolean {
  return leases(state) || (state.ready && opening(state));
}

export function nextSend(state: ViewLeaseState): Send | null {
  if (!canPost(state)) return null;
  return opening(state) && state.opens > state.first ? "resume" : "plain";
}

export function shouldPostNow(prev: ViewLeaseState, next: ViewLeaseState): boolean {
  if (!canPost(next) || prev.posting !== next.posting) return false;
  if (!canPost(prev) || next.opens !== prev.opens) return true;
  if (!leases(next)) return false;
  if (!leases(prev)) return true;
  if (selectedOf(next) !== selectedOf(prev)) return true;
  const had = new Set(union(prev));
  return union(next).some((a) => !had.has(a));
}
