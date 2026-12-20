import { addDayStr, toLocalIso } from "@/lib/dateRange";
import { type RecordQuery, type RecordSort } from "@/hooks/useAutoFollowList";

export type AutoFollowPeriod = "total" | "today" | "yesterday" | "7d" | "30d";
export type AutoFollowPeriodChoice = AutoFollowPeriod | "custom";

export interface AutoFollowDetailsState {
  period: AutoFollowPeriodChoice;
  from: string;
  to: string;
  sort: RecordSort;
  order: RecordQuery["order"];
  page: number;
}

export type AutoFollowDetailsAction =
  | { type: "period"; period: AutoFollowPeriod; today: string }
  | { type: "range"; from: string; to: string }
  | { type: "reset" }
  | { type: "sort"; key: RecordSort }
  | { type: "page"; page: number };

export const INITIAL_DETAILS_STATE: AutoFollowDetailsState = {
  period: "total",
  from: "",
  to: "",
  sort: "followed_at",
  order: "desc",
  page: 1,
};

const PERIOD_DAYS: Record<Exclude<AutoFollowPeriod, "total">, [back: number, span: number]> = {
  today: [0, 1], yesterday: [1, 1], "7d": [0, 7], "30d": [0, 30],
};

export function buildRecordQuery(
  state: AutoFollowDetailsState,
  tz: string,
  pageSize: number,
): RecordQuery {
  return {
    sort: state.sort,
    order: state.order,
    start: toLocalIso(state.from || null, false, tz),
    end: state.to ? toLocalIso(addDayStr(state.to, 1), false, tz) : null,
    limit: pageSize,
    offset: (state.page - 1) * pageSize,
  };
}

function normalizePage(page: number): number {
  return Number.isFinite(page) ? Math.max(1, Math.floor(page)) : 1;
}

export function autoFollowDetailsReducer(
  state: AutoFollowDetailsState,
  action: AutoFollowDetailsAction,
): AutoFollowDetailsState {
  switch (action.type) {
    case "period": {
      if (action.period === "total") return { ...state, period: "total", from: "", to: "", page: 1 };
      const [back, span] = PERIOD_DAYS[action.period];
      const to = addDayStr(action.today, -back);
      const from = addDayStr(to, 1 - span);
      return { ...state, period: action.period, from, to, page: 1 };
    }
    case "range": {
      const period: AutoFollowPeriodChoice = !action.from && !action.to ? "total" : "custom";
      return { ...state, period, from: action.from, to: action.to, page: 1 };
    }
    case "reset":
      return { ...state, period: "total", from: "", to: "", page: 1 };
    case "sort":
      return action.key === state.sort
        ? { ...state, order: state.order === "desc" ? "asc" : "desc", page: 1 }
        : { ...state, sort: action.key, order: "desc", page: 1 };
    case "page": {
      const page = normalizePage(action.page);
      return page === state.page ? state : { ...state, page };
    }
  }
}
