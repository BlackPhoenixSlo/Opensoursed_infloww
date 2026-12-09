import { shiftYears } from "@/lib/dateRange";
import { isoDay } from "@/lib/fanvueManagerRoute";
import type { PageParams } from "@/lib/fanvueReads";

import type { FrameQuery } from "./ReadFrame";

export type ListRange = { from: string; to: string };

export type ListView<T extends string | null = string | null, F extends string = string, S extends string = string> = {
  tab: T;
  filter: F;
  search: string;
  sort: S;
  range: ListRange | null;
  cursor: number | null;
};

export type ListAction<V extends ListView = ListView> =
  | { type: "setTab"; tab: V["tab"] }
  | { type: "setFilter"; filter: V["filter"] }
  | { type: "setSearch"; search: string }
  | { type: "setSort"; sort: V["sort"] }
  | { type: "setRange"; range: ListRange | null }
  | { type: "more"; cursor: number }
  | { type: "reset"; to: V };

const sameRange = (a: ListRange | null, b: ListRange | null) => a === b || (!!a && !!b && a.from === b.from && a.to === b.to);

function change<V extends ListView>(state: V, patch: Partial<V>, same: boolean): V {
  return same && state.cursor === null ? state : { ...state, ...patch, cursor: null };
}

export function fanvueListView<V extends ListView>(state: V, action: ListAction<V>): V {
  switch (action.type) {
    case "setTab":
      return change(state, { tab: action.tab } as Partial<V>, action.tab === state.tab);
    case "setFilter":
      return change(state, { filter: action.filter } as Partial<V>, action.filter === state.filter);
    case "setSearch":
      return change(state, { search: action.search } as Partial<V>, action.search === state.search);
    case "setSort":
      return change(state, { sort: action.sort } as Partial<V>, action.sort === state.sort);
    case "setRange":
      return change(state, { range: action.range } as Partial<V>, sameRange(action.range, state.range));
    case "more":
      return action.cursor === state.cursor ? state : { ...state, cursor: action.cursor };
    case "reset":
      return { ...action.to, cursor: null };
  }
}

export const isDay = isoDay;

export const RANGE_REFUSAL = {
  partial: "Pick both a start and an end date.",
  reversed: "The end date can't be before the start date.",
  span: "Selected time frame cannot be more than a year",
} as const;

export function rangeRefusal(r: ListRange | null): string | null {
  if (r === null) return null;
  if (!isDay(r.from) || !isDay(r.to)) return RANGE_REFUSAL.partial;
  if (r.from > r.to) return RANGE_REFUSAL.reversed;
  const cap = shiftYears(r.from, 1);
  if (isDay(cap) && r.to > cap) return RANGE_REFUSAL.span;
  return null;
}

export const rangeValid = (r: ListRange | null): boolean => rangeRefusal(r) === null;

export function pageOffsets(cursor: number | null, size: number): number[] {
  const last = Math.max(0, cursor ?? 0);
  return Array.from({ length: Math.floor(last / size) + 1 }, (_, i) => i * size);
}

export type LoadedState<V extends ListView> = { view: V; loaded: number };

export function loadedPages<V extends ListView>(size: number, clientOnly: readonly ListAction["type"][]) {
  const keep: ReadonlySet<ListAction["type"]> = new Set(clientOnly);
  const reducer = (s: LoadedState<V>, a: ListAction<V>): LoadedState<V> => {
    const view = fanvueListView(s.view, a);
    const loaded = a.type === "more" ? Math.max(s.loaded, Math.floor(a.cursor / size) + 1) : keep.has(a.type) ? s.loaded : 1;
    return view === s.view && loaded === s.loaded ? s : { view, loaded };
  };
  const build = (s: LoadedState<V>): PageParams[] => pageOffsets((s.loaded - 1) * size, size).map((offset) => ({ limit: size, offset }));
  const more = (s: LoadedState<V>): ListAction<V> => ({ type: "more", cursor: s.loaded * size });
  return { reducer, build, more };
}

export function mergeFrames<D>(qs: readonly FrameQuery<D>[]): FrameQuery<D[]> {
  const failed = qs.filter((q) => q.isError);
  return {
    data: qs.every((q) => q.data !== undefined) ? qs.map((q) => q.data as D) : undefined,
    error: failed[0]?.error ?? null,
    isPending: qs.some((q) => q.isPending),
    isError: failed.length > 0,
    isFetching: qs.some((q) => q.isFetching),
    refetch: () => Promise.all(failed.map((q) => q.refetch())),
  };
}
