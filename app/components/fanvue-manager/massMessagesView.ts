import type { FanvueMassMessage, PageParams } from "@/lib/fanvueReads";

import { localDay } from "./fanvueDays";
import { loadedPages, rangeValid, type ListView, type LoadedState } from "./fanvueListView";

export const MASS_FILTERS = ["all", "sent", "scheduled"] as const;
export type MassFilter = (typeof MASS_FILTERS)[number];
export const MASS_SORTS = ["newest", "oldest"] as const;
export type MassSort = (typeof MASS_SORTS)[number];
export type MassView = ListView<null, MassFilter, MassSort>;

export const MASS_PAGE = 20;

export const MASS_INITIAL: MassView = { tab: null, filter: "all", search: "", sort: "newest", range: null, cursor: null };

export type MassState = LoadedState<MassView>;

export const MASS_STATE: MassState = { view: MASS_INITIAL, loaded: 1 };

const mass = loadedPages<MassView>(MASS_PAGE, ["setFilter", "setSort", "setRange"]);

export const massState = mass.reducer;

export const buildMassQuery = (s: MassState): PageParams[] | null => (rangeValid(s.view.range) ? mass.build(s) : null);

export const massMore = mass.more;

export const massAt = (m: FanvueMassMessage): string | undefined => m.scheduledDate ?? m.date;

const atMs = (m: FanvueMassMessage): number => Date.parse(massAt(m) ?? "") || 0;

export const massStatus = (m: FanvueMassMessage, now: Date): "sent" | "scheduled" =>
  atMs(m) > now.getTime() ? "scheduled" : "sent";

export function selectMass(rows: FanvueMassMessage[], v: MassView, now: Date): FanvueMassMessage[] {
  const r = v.range;
  return rows
    .filter((m) => v.filter === "all" || massStatus(m, now) === v.filter)
    .filter((m) => {
      if (!r) return true;
      const at = massAt(m);
      if (!at) return false;
      const day = localDay(new Date(at));
      return day >= r.from && day <= r.to;
    })
    .sort((a, b) => {
      const d = atMs(a) - atMs(b);
      return v.sort === "newest" ? -d : d;
    });
}
