import { isLacksCode, type FanvueList, type LacksCode, type ListsResp, type ListUsersResp, type PageParams } from "@/lib/fanvueReads";
import { RelayError } from "@/lib/relay";

import { loadedPages, pageOffsets, type ListAction, type ListView, type LoadedState } from "./fanvueListView";

export const LIST_TYPES = ["all", "smart", "custom"] as const;
export type ListTypeFilter = (typeof LIST_TYPES)[number];
export const LIST_SORTS = ["name", "members"] as const;
export type ListSort = (typeof LIST_SORTS)[number];
export type ListsView = ListView<null, ListTypeFilter, ListSort>;

export const LISTS_PAGE = 50;
export const LISTS_FIND_PAGES = 10;
export const LISTS_FIND_CAP = LISTS_FIND_PAGES * LISTS_PAGE;

export const LISTS_INITIAL: ListsView = { tab: null, filter: "all", search: "", sort: "name", range: null, cursor: null };

export type ListsState = LoadedState<ListsView>;

export const LISTS_STATE: ListsState = { view: LISTS_INITIAL, loaded: 1 };

const lists = loadedPages<ListsView>(LISTS_PAGE, ["setFilter", "setSearch", "setSort"]);

export const listsState = lists.reducer;

export const buildListsQuery = lists.build;

export const listsMore = lists.more;

export function selectLists(rows: FanvueList[], v: ListsView): FanvueList[] {
  const q = v.search.trim().toLowerCase();
  return rows
    .filter((l) => v.filter === "all" || l.type === v.filter)
    .filter((l) => !q || (l.name ?? "").toLowerCase().includes(q))
    .sort((a, b) => (v.sort === "members" ? b.usersCount - a.usersCount : 0) || (a.name ?? "").localeCompare(b.name ?? ""));
}

export type MembersView = ListView<null, "all", "default">;

export const MEMBERS_PAGE = 50;

export const MEMBERS_INITIAL: MembersView = { tab: null, filter: "all", search: "", sort: "default", range: null, cursor: null };

export const buildMembersQuery = (v: MembersView): PageParams[] =>
  pageOffsets(v.cursor, MEMBERS_PAGE).map((offset) => ({ limit: MEMBERS_PAGE, offset }));

export const membersMore = (pages: number): ListAction<MembersView> => ({ type: "more", cursor: pages * MEMBERS_PAGE });

export const membersHasMore = (pages: readonly ListUsersResp[]): boolean => (pages.at(-1)?.length ?? 0) === MEMBERS_PAGE;

export type ListKind = FanvueList["type"];

export const listHref = (l: Pick<FanvueList, "id" | "type">): string =>
  l.type === "custom" ? `/lists/custom/${l.id}` : `/lists/${l.id}`;

export type FoundList = { row: FanvueList | null; partial: boolean };

export function findPaging(id: string, got: readonly ListsResp[], maxPages = LISTS_FIND_PAGES): { next: PageParams | null; found: FoundList | null } {
  const row = got.flatMap((g) => g.list).find((l) => String(l.id) === id) ?? null;
  if (row) return { next: null, found: { row, partial: false } };
  if (got.length > 0 && !got.at(-1)!.hasMore) return { next: null, found: { row: null, partial: false } };
  if (got.length >= maxPages) return { next: null, found: { row: null, partial: true } };
  return { next: { limit: LISTS_PAGE, offset: got.length * LISTS_PAGE }, found: null };
}

export async function findList(read: (p: PageParams) => Promise<ListsResp>, id: string, maxPages = LISTS_FIND_PAGES): Promise<FoundList> {
  const got: ListsResp[] = [];
  for (;;) {
    const { next, found } = findPaging(id, got, maxPages);
    if (found) return found;
    got.push(await read(next!));
  }
}

export const listOn = (found: FoundList, kind: ListKind): FanvueList | null => (found.row?.type === kind ? found.row : null);

export const missingList = (err: unknown): boolean => err instanceof RelayError && err.status === 404;

export const listGaps = (pages: readonly (ListsResp | undefined)[]): LacksCode[] =>
  [...new Set(pages.flatMap((p) => p?.gaps ?? []).filter(isLacksCode))];
