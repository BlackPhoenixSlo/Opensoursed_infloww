import { accountCan } from "@/lib/platform";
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
  filter: string;
  tabArrivals: Readonly<Record<string, number>>;
}

export type MarkRead = "none" | "due" | "sent";

export type BellAction =
  | { type: "open"; agencyUnread: number }
  | { type: "openAgency" }
  | { type: "close" }
  | { type: "pane"; pane: BellPane }
  | { type: "tabsFull"; full: boolean }
  | { type: "arrived"; tabs?: readonly string[] }
  | { type: "cleared" }
  | { type: "markReadSent" }
  | { type: "filter"; id: string };

export const initialBellState: BellState = {
  open: false, pane: "of", arrivals: 0, tabsFull: false, markRead: "none", filter: "all", tabArrivals: {},
};

export function initBell(stored: string | null, ids: readonly string[]): BellState {
  return { ...initialBellState, filter: stored && ids.includes(stored) ? stored : (ids[0] ?? "all") };
}

export const ALL_FILTER = "all";

export function arrivalTabs(typeKey: string | null | undefined, ids: readonly string[]): string[] {
  return ids.filter((id) => id === ALL_FILTER || id === typeKey);
}

function seenTab(tabArrivals: BellState["tabArrivals"], id: string): BellState["tabArrivals"] {
  if (!tabArrivals[id]) return tabArrivals;
  const next = { ...tabArrivals };
  delete next[id];
  return next;
}

export function ofListOnScreen(s: BellState): boolean {
  return s.open && s.pane === "of";
}

export function notificationBellReducer(state: BellState, action: BellAction): BellState {
  switch (action.type) {
    case "open": {
      if (state.open) return state;
      const pane: BellPane = state.arrivals === 0 && action.agencyUnread > 0 ? "agency" : "of";
      return {
        ...state, open: true, pane, arrivals: 0, tabsFull: false, markRead: pane === "of" ? "due" : "none",
        tabArrivals: pane === "of" ? seenTab(state.tabArrivals, state.filter) : state.tabArrivals,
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
        markRead: ofShown && state.markRead === "none" ? "due" : state.markRead,
        tabArrivals: ofShown ? seenTab(state.tabArrivals, state.filter) : state.tabArrivals,
      };
    }
    case "tabsFull":
      return state.tabsFull === action.full ? state : { ...state, tabsFull: action.full };
    case "arrived": {
      const shown = ofListOnScreen(state);
      const tabs = (action.tabs ?? []).filter((id) => !(shown && id === state.filter));
      if (shown && tabs.length === 0) return state;
      const tabArrivals = { ...state.tabArrivals };
      for (const id of tabs) tabArrivals[id] = Math.min(BADGE_MAX, (tabArrivals[id] ?? 0) + 1);
      return {
        ...state, tabArrivals,
        arrivals: shown ? state.arrivals : Math.min(BADGE_MAX, state.arrivals + 1),
      };
    }
    case "cleared":
      return state.arrivals === 0 ? state : { ...state, arrivals: 0 };
    case "markReadSent":
      return state.markRead === "due" ? { ...state, markRead: "sent" } : state;
    case "filter":
      return {
        ...state, filter: action.id,
        tabArrivals: ofListOnScreen(state) ? seenTab(state.tabArrivals, action.id) : state.tabArrivals,
      };
  }
}

export type CachedCount = (accountId: string) => number | undefined;

export function cachedCountSum(ids: readonly string[], countOf: CachedCount): number {
  return ids.reduce((sum, id) => sum + (countOf(id) ?? 0), 0);
}

export function markAllTargets(
  ids: readonly string[], countOf: CachedCount, readAt: (accountId: string) => number, since: number,
): string[] {
  return ids.filter((id) => !(countOf(id) === 0 && readAt(id) > since));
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
