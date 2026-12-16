import { accountCan } from "@/lib/platformTable";
import { ALL_FILTER, type FilterId } from "@/lib/notifSettings";
import type { AccountMeta } from "@/lib/relay";

export const BADGE_MAX = 999;

export const OPEN_AGENCY_EVENT = "chatterly:open-agency-notifications";

export type BellPane = "of" | "agency" | "settings";

export interface BellState {
  open: boolean;
  pane: BellPane;
  arrivals: number;
  tabsFull: boolean;
  markRead: MarkRead;
  filter: FilterId;
  perTab: boolean;
  landing: FilterId;
  visited: readonly FilterId[];
  readsDue: readonly FilterId[];
}

export type MarkRead = "none" | "due" | "sent";

export type BellAction =
  | { type: "open"; agencyUnread: number }
  | { type: "openAgency" }
  | { type: "close" }
  | { type: "pane"; pane: BellPane }
  | { type: "tabsFull"; full: boolean }
  | { type: "arrived" }
  | { type: "cleared" }
  | { type: "scopeChanged" }
  | { type: "markReadSent" }
  | { type: "readsSent" }
  | { type: "filter"; id: FilterId };

export const initialBellState: BellState = {
  open: false, pane: "of", arrivals: 0, tabsFull: false, markRead: "none", filter: ALL_FILTER,
  perTab: false, landing: ALL_FILTER, visited: [], readsDue: [],
};

export function initBell(stored: string | null, ids: readonly FilterId[]): BellState {
  return { ...initialBellState, filter: ids.find((id) => id === stored) ?? ids[0] ?? ALL_FILTER };
}

export function initPerTabBell(ids: readonly FilterId[]): BellState {
  const landing = ids[0] ?? ALL_FILTER;
  return { ...initialBellState, perTab: true, landing, filter: landing };
}

function pickTab(state: BellState, id: FilterId): BellState {
  if (!state.perTab || !ofListOnScreen(state) || id === state.filter) return { ...state, filter: id };
  const back = state.visited.includes(id);
  return {
    ...state, filter: id,
    visited: back ? state.visited : [...state.visited, id],
    readsDue: back && !state.readsDue.includes(id) ? [...state.readsDue, id] : state.readsDue,
  };
}

export function ofListOnScreen(s: BellState): boolean {
  return s.open && s.pane === "of";
}

export function notificationBellReducer(state: BellState, action: BellAction): BellState {
  switch (action.type) {
    case "open": {
      if (state.open) return state;
      if (state.perTab) {
        return {
          ...state, open: true, pane: "of", arrivals: 0, tabsFull: false, filter: state.landing,
          visited: [state.landing], readsDue: [],
        };
      }
      const pane: BellPane = state.arrivals === 0 && action.agencyUnread > 0 ? "agency" : "of";
      return {
        ...state, open: true, pane, arrivals: 0, tabsFull: false, markRead: pane === "of" ? "due" : "none",
      };
    }
    case "openAgency":
      if (state.open) return state.pane === "agency" ? state : { ...state, pane: "agency", tabsFull: false };
      return { ...state, open: true, pane: "agency", tabsFull: false, markRead: "none" };
    case "close":
      return state.open ? { ...state, open: false } : state;
    case "pane": {
      const ofShown = state.open && action.pane === "of";
      return {
        ...state, pane: action.pane,
        arrivals: ofShown ? 0 : state.arrivals,
        markRead: ofShown && !state.perTab && state.markRead === "none" ? "due" : state.markRead,
      };
    }
    case "tabsFull":
      return state.tabsFull === action.full ? state : { ...state, tabsFull: action.full };
    case "arrived":
      return ofListOnScreen(state) ? state : { ...state, arrivals: Math.min(BADGE_MAX, state.arrivals + 1) };
    case "scopeChanged":
      return state.open && state.perTab ? { ...state, visited: [state.filter], readsDue: [] } : state;
    case "cleared":
      return state.arrivals === 0 ? state : { ...state, arrivals: 0 };
    case "markReadSent":
      return state.markRead === "due" ? { ...state, markRead: "sent" } : state;
    case "readsSent":
      return state.readsDue.length ? { ...state, readsDue: [] } : state;
    case "filter":
      return pickTab(state, action.id);
  }
}

type PlatformAccount = Pick<AccountMeta, "id" | "platform">;

export function markAllControl(liveIds: readonly string[], accounts: readonly PlatformAccount[]): { ids: string[]; shown: boolean } {
  const ids = liveIds.filter((id) => accountCan(accounts, id, "notifications_read"));
  return { ids, shown: liveIds.length === 0 || ids.length > 0 };
}

export function markAllStatus(failed: number, of: number): string | null {
  return failed > 0 ? `${failed} of ${of} Creator${of === 1 ? "" : "s"} failed` : null;
}

export interface MarkAllState { marking: boolean; status: string | null }

export type MarkAllAction = { type: "start" } | { type: "done"; failed: number; of: number };

export const initialMarkAll: MarkAllState = { marking: false, status: null };

export function markAllReducer(_state: MarkAllState, action: MarkAllAction): MarkAllState {
  switch (action.type) {
    case "start":
      return { marking: true, status: null };
    case "done":
      return { marking: false, status: markAllStatus(action.failed, action.of) };
  }
}
