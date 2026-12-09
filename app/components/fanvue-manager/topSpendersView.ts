import type { TopSpendersParams } from "@/lib/fanvueReads";

import { defaultRange } from "./fanvueDays";
import { fanvueListView, rangeValid, type ListAction, type ListView } from "./fanvueListView";

export const TOP_SORTS = ["total", "subscribes", "tips", "messages"] as const;
export type TopSort = (typeof TOP_SORTS)[number];
export type TopView = ListView<null, "all", TopSort>;
export type TopState = { view: TopView; offsets: readonly number[] };

export const topInitial = (today: string): TopState => ({
  view: { tab: null, filter: "all", search: "", sort: "total", range: defaultRange(today), cursor: null },
  offsets: [0],
});

export function topReducer(s: TopState, a: ListAction<TopView>): TopState {
  const view = fanvueListView(s.view, a);
  if (a.type === "more") return a.cursor > (s.offsets.at(-1) ?? 0) ? { view, offsets: [...s.offsets, a.cursor] } : s;
  return view === s.view ? s : { view, offsets: [0] };
}

export function buildTopQuery({ view, offsets }: TopState): TopSpendersParams[] | null {
  if (!rangeValid(view.range)) return null;
  const period = view.range ? { start: view.range.from, end: view.range.to } : {};
  return offsets.map((offset) => ({ by: view.sort, ...period, offset }));
}

export const topMore = (loadedRows: number): ListAction<TopView> => ({ type: "more", cursor: loadedRows });
