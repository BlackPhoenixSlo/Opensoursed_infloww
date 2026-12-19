import type { PaneRow } from "./customsPaneReducer";

export interface UntrackedRow {
  account_id: string;
  account_name: string;
  qualifying_tips: number;
  biggest_cents: number;
}

export interface CustomRow extends PaneRow {
  order_count?: number;
  lifetime_spend_cents: number;
  chat_href: string;
}

export interface Busy {
  key: string;
  fan: string;
}

export interface CustomsTabState {
  rows: CustomRow[] | null;
  untracked: UntrackedRow[];
  failedCells: string[] | undefined;
  err: string | null;
  busy: Busy | null;
}

export const INITIAL_CUSTOMS_TAB: CustomsTabState = {
  rows: null,
  untracked: [],
  failedCells: undefined,
  err: null,
  busy: null,
};

export type CustomsTabAction =
  | { type: "loadOk"; rows: CustomRow[]; untracked: UntrackedRow[]; failedCells?: string[] }
  | { type: "loadErr"; err: string }
  | { type: "clearStart"; busy: Busy }
  | { type: "clearOk"; accountId: string; fanId: CustomRow["fan_id"] }
  | { type: "clearErr"; err: string };

export function customsTabReducer(s: CustomsTabState, a: CustomsTabAction): CustomsTabState {
  switch (a.type) {
    case "loadOk":
      return { ...s, rows: a.rows, untracked: a.untracked, failedCells: a.failedCells, err: null };
    case "loadErr":
      return { ...s, rows: [], untracked: [], failedCells: undefined, err: a.err };
    case "clearStart":
      return { ...s, busy: a.busy, err: null };
    case "clearOk":
      return {
        ...s,
        rows: (s.rows ?? []).filter((x) => !(x.account_id === a.accountId && x.fan_id === a.fanId)),
        busy: null,
        err: null,
      };
    case "clearErr":
      return { ...s, busy: null, err: a.err };
  }
}

export function canClear(s: CustomsTabState): boolean {
  return s.busy === null;
}

export function buildClearPayload(r: Pick<CustomRow, "account_id" | "fan_id">): {
  account_id: string;
  fan_id: CustomRow["fan_id"];
} {
  return { account_id: r.account_id, fan_id: r.fan_id };
}
