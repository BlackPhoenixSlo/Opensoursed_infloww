import type { FanId } from "@/lib/fanId";
import { vaultFiltersReducer, type MediaType, type PickerFanState, type Sort, type VaultFilterState } from "./vaultPickerFilters";
import { initialCapForScroll } from "./vaultPickerPersist";

export type ViewFilters = Pick<VaultFilterState, "listId" | "sort" | "type" | "query" | "lengthRange" | "hideSeen">;

export interface SavedFanRecord {
  scope: string;
  listId: FanId | null;
  sort: Sort;
  type: MediaType;
  scrollTop: number;
}

export const MAX_SCROLL_RESTORE_PAGES = 6;

export function pickerScopeKey(accountId: string | null, fanId: FanId | null): string {
  return `${accountId ?? ""}:${fanId ?? ""}`;
}

export function viewFilterKey(f: ViewFilters): string {
  return JSON.stringify([f.listId ?? null, f.sort, f.type, f.query, f.lengthRange, f.hideSeen]);
}

export function hydratedViewFilters(
  saved: PickerFanState | null,
  current?: Pick<VaultFilterState, "lengthRange" | "hideSeen">,
): ViewFilters {
  const next = vaultFiltersReducer(
    {
      type: "all",
      listId: null,
      sort: "newest",
      queryInput: "",
      query: "",
      lengthRange: current?.lengthRange ?? "any",
      hideSeen: current?.hideSeen ?? false,
    },
    { type: "hydrate", saved },
  );
  return {
    listId: next.listId,
    sort: next.sort,
    type: next.type,
    query: next.query,
    lengthRange: next.lengthRange,
    hideSeen: next.hideSeen,
  };
}

export function capScopeKey(open: boolean, accountId: string | null, f: ViewFilters): string {
  return `${open ? "1" : "0"}:${accountId ?? ""}:${viewFilterKey(f)}`;
}

export function isScrollPersistableView(f: Pick<VaultFilterState, "query" | "lengthRange" | "hideSeen">): boolean {
  return !f.query && f.lengthRange === "any" && !f.hideSeen;
}

export function savedRecordFor(
  accountId: string | null,
  fanId: FanId | null,
  saved: PickerFanState | null,
): SavedFanRecord {
  return {
    scope: pickerScopeKey(accountId, fanId),
    listId: saved?.listId ?? null,
    sort: saved?.sort ?? "newest",
    type: saved?.type ?? "all",
    scrollTop: saved?.scrollTop ?? 0,
  };
}

export function sameSavedRecord(a: SavedFanRecord | null, b: SavedFanRecord): boolean {
  return a !== null
    && a.scope === b.scope
    && a.listId === b.listId
    && a.sort === b.sort
    && a.type === b.type
    && a.scrollTop === b.scrollTop;
}

export function defaultRenderCap(
  savedScrollTop: number,
  f: Pick<VaultFilterState, "query" | "lengthRange" | "hideSeen">,
  step: number,
): number {
  return savedScrollTop > 0 && isScrollPersistableView(f)
    ? initialCapForScroll(savedScrollTop, step)
    : step;
}

export type ScrollRestoreDecision = "done" | "expandCap" | "loadMore" | "wait";

export function scrollRestoreStep(input: {
  target: number;
  currentScrollTop: number;
  renderedLen: number;
  visibleLen: number;
  hasMore: boolean;
  isFetching: boolean;
  isFetchingNextPage: boolean;
  pagesLoaded: number;
  maxPages?: number;
}): ScrollRestoreDecision {
  const maxPages = input.maxPages ?? MAX_SCROLL_RESTORE_PAGES;
  if (input.target <= 0 || input.currentScrollTop >= input.target - 8) return "done";
  if (input.renderedLen < input.visibleLen) return "expandCap";
  if (input.isFetching || input.isFetchingNextPage) return "wait";
  if (input.hasMore && input.pagesLoaded < maxPages) return "loadMore";
  return "done";
}

export function capForIndex(index: number, step: number, visibleLen: number): number {
  if (visibleLen <= 0 || step <= 0) return Math.max(0, step);
  const needed = Math.ceil((index + 1) / step) * step;
  return Math.min(visibleLen, Math.max(step, needed));
}
