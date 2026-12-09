import { describe, expect, it } from "vitest";

import type { FanvueList, ListsResp } from "@/lib/fanvueReads";
import { RelayError } from "@/lib/relay";

import { fanvueListView, type ListAction } from "./fanvueListView";
import {
  buildListsQuery, buildMembersQuery, findList, findPaging, listGaps, listHref, listOn, LISTS_INITIAL, LISTS_PAGE, LISTS_STATE, listsMore, listsState,
  MEMBERS_INITIAL, MEMBERS_PAGE, membersHasMore, membersMore, missingList, selectLists, type ListsState, type ListsView, type MembersView,
} from "./listsView";

const two: ListsState = { view: LISTS_INITIAL, loaded: 2 };
const row = (id: number, type: "smart" | "custom", name: string, usersCount: number): FanvueList => ({ id, type, name, usersCount });

describe("listsState and buildListsQuery", () => {
  const cases: [string, ListAction<ListsView>, Partial<ListsView>, number][] = [
    ["type filter keeps the loaded pages", { type: "setFilter", filter: "smart" }, { filter: "smart" }, 2],
    ["search keeps the loaded pages", { type: "setSearch", search: "vip" }, { search: "vip" }, 2],
    ["sort keeps the loaded pages", { type: "setSort", sort: "members" }, { sort: "members" }, 2],
    ["more widens", listsMore(two), { cursor: 2 * LISTS_PAGE }, 3],
    ["reset drops back to one page", { type: "reset", to: LISTS_INITIAL }, {}, 1],
  ];
  it.each(cases)("%s", (_n, action, view, loaded) => {
    expect(listsState(two, action)).toEqual({ view: { ...two.view, ...view }, loaded });
    expect(buildListsQuery(listsState(two, action))).toHaveLength(loaded);
  });

  it("asks page by page at the Fanvue size cap", () => {
    expect(buildListsQuery(LISTS_STATE)).toEqual([{ limit: 50, offset: 0 }]);
    expect(buildListsQuery(listsState(LISTS_STATE, listsMore(LISTS_STATE)))).toEqual([{ limit: 50, offset: 0 }, { limit: 50, offset: 50 }]);
  });

  it("no-op keeps identity", () => {
    expect(listsState(LISTS_STATE, { type: "setFilter", filter: "all" })).toBe(LISTS_STATE);
    expect(listsState(LISTS_STATE, { type: "setSearch", search: "" })).toBe(LISTS_STATE);
  });
});

describe("selectLists", () => {
  const rows = [row(1, "custom", "VIP fans", 3), row(2, "smart", "Subscribers", 12), row(3, "custom", "Big tippers", 12), row(4, "smart", "Expired", 0)];
  const ids = (v: Partial<ListsView>) => selectLists(rows, { ...LISTS_INITIAL, ...v }).map((l) => l.id);
  it.each<[string, Partial<ListsView>, number[]]>([
    ["name A to Z by default", {}, [3, 4, 2, 1]],
    ["most members first, ties by name", { sort: "members" }, [3, 2, 1, 4]],
    ["smart only", { filter: "smart" }, [4, 2]],
    ["custom only", { filter: "custom" }, [3, 1]],
    ["search ignores case and spaces", { search: "  vip " }, [1]],
    ["search plus filter", { search: "s", filter: "smart" }, [2]],
    ["nothing matches", { search: "zzz" }, []],
  ])("%s", (_n, v, want) => {
    expect(ids(v)).toEqual(want);
  });
});

describe("members paging", () => {
  it("Load more widens the cursor; the query covers every page", () => {
    expect(buildMembersQuery(MEMBERS_INITIAL)).toEqual([{ limit: MEMBERS_PAGE, offset: 0 }]);
    const two = fanvueListView<MembersView>(MEMBERS_INITIAL, membersMore(1));
    expect(buildMembersQuery(two)).toEqual([{ limit: MEMBERS_PAGE, offset: 0 }, { limit: MEMBERS_PAGE, offset: MEMBERS_PAGE }]);
    expect(buildMembersQuery(fanvueListView<MembersView>(two, { type: "reset", to: MEMBERS_INITIAL }))).toHaveLength(1);
  });

  it.each([
    [[], false],
    [[Array(MEMBERS_PAGE).fill({ id: 1 })], true],
    [[Array(MEMBERS_PAGE).fill({ id: 1 }), [{ id: 2 }]], false],
  ])("a full last page means more (%#)", (pages, want) => {
    expect(membersHasMore(pages)).toBe(want);
  });
});

describe("list paths and lookup", () => {
  it("the row's type picks the path, never the id's shape", () => {
    expect(listHref({ id: 700000000300005, type: "smart" })).toBe("/lists/700000000300005");
    expect(listHref({ id: 700000000300001, type: "custom" })).toBe("/lists/custom/700000000300001");
  });

  const page = (ids: number[], hasMore: boolean): ListsResp => ({ list: ids.map((i) => row(i, i % 2 ? "custom" : "smart", `L${i}`, 1)), hasMore });

  it.each<[string, ListsResp[], number, ReturnType<typeof findPaging>]>([
    ["first read", [], 10, { next: { limit: LISTS_PAGE, offset: 0 }, found: null }],
    ["found on page one", [page([1, 2], true)], 10, { next: null, found: { row: row(2, "smart", "L2", 1), partial: false } }],
    ["not on page one, more to read", [page([1], true)], 10, { next: { limit: LISTS_PAGE, offset: LISTS_PAGE }, found: null }],
    ["no more pages: not found", [page([1], false)], 10, { next: null, found: { row: null, partial: false } }],
    ["page cap reached: not found, partial", [page([1], true), page([3], true)], 2, { next: null, found: { row: null, partial: true } }],
  ])("%s", (_n, got, max, want) => {
    expect(findPaging("2", got, max)).toEqual(want);
  });

  it("findList reads until it finds the id", async () => {
    const calls: unknown[] = [];
    const found = await findList(async (p) => {
      calls.push(p);
      return p.offset ? page([5], false) : page([1, 3], true);
    }, "5");
    expect(found.row?.id).toBe(5);
    expect(calls).toEqual([{ limit: LISTS_PAGE, offset: 0 }, { limit: LISTS_PAGE, offset: LISTS_PAGE }]);
  });

  it("a row on the other path is not this list", () => {
    const found = { row: row(5, "custom", "x", 1), partial: false };
    expect(listOn(found, "custom")).toBe(found.row);
    expect(listOn(found, "smart")).toBeNull();
    expect(listOn({ row: null, partial: false }, "custom")).toBeNull();
  });

  it("only a 404 reads as a missing list", () => {
    expect(missingList(new RelayError(404, { detail: "not found" }, "not found"))).toBe(true);
    expect(missingList(new RelayError(503, { detail: "x" }, "x"))).toBe(false);
    expect(missingList(new Error("x"))).toBe(false);
    expect(missingList(null)).toBe(false);
  });
});

describe("listGaps", () => {
  it.each<[string, (ListsResp | undefined)[], string[]]>([
    ["no pages", [], []],
    ["no gaps field", [{ list: [], hasMore: false }], []],
    ["one lack", [{ list: [], hasMore: false, gaps: ["platform_lacks:dynamic_lists"] }], ["platform_lacks:dynamic_lists"]],
    ["deduped over pages, loading page skipped", [
      { list: [], hasMore: true, gaps: ["platform_lacks:dynamic_lists"] }, undefined,
      { list: [], hasMore: false, gaps: ["platform_lacks:dynamic_lists"] },
    ], ["platform_lacks:dynamic_lists"]],
    ["non-lack codes dropped", [{ list: [], hasMore: false, gaps: ["not_built:x", "junk"] }], []],
  ])("%s", (_, pages, want) => {
    expect(listGaps(pages)).toEqual(want);
  });
});
