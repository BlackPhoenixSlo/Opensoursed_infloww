import { describe, expect, it } from "vitest";

import {
  capForIndex, capScopeKey, defaultRenderCap, hydratedViewFilters, isScrollPersistableView,
  pickerScopeKey, sameSavedRecord, savedRecordFor, scrollRestoreStep, viewFilterKey,
  type ScrollRestoreDecision,
} from "./vaultPickerViewState";

describe("vaultPickerViewState", () => {
  it("builds consistent canonical filter and cap keys without null/empty or delimiter collisions", () => {
    const base = hydratedViewFilters(null);
    const withEmptyFolder = { ...base, listId: "" };
    expect(viewFilterKey(base)).not.toBe(viewFilterKey(withEmptyFolder));
    const pipeQuery = { ...base, query: "a|b" };
    expect(viewFilterKey(pipeQuery)).not.toBe(viewFilterKey({ ...base, query: "a" }));
    expect(capScopeKey(true, "a1", base)).not.toBe(capScopeKey(false, "a1", base));
    expect(pickerScopeKey("a1", 7)).toBe("a1:7");
    expect(hydratedViewFilters({ listId: 9, sort: "oldest", type: "video" }, { lengthRange: "under-1", hideSeen: true })).toEqual({
      listId: 9, sort: "oldest", type: "video", query: "", lengthRange: "under-1", hideSeen: true,
    });
  });

  it.each<[string, { query: string; lengthRange: "any" | "under-1"; hideSeen: boolean }, boolean]>([
    ["base view", { query: "", lengthRange: "any", hideSeen: false }, true],
    ["active search", { query: "red", lengthRange: "any", hideSeen: false }, false],
    ["duration filter", { query: "", lengthRange: "under-1", hideSeen: false }, false],
    ["hideSeen active", { query: "", lengthRange: "any", hideSeen: true }, false],
  ])("isScrollPersistableView: %s → %s", (_n, f, want) => {
    expect(isScrollPersistableView(f)).toBe(want);
  });

  it("defaultRenderCap expands only for persistable views with saved scroll", () => {
    expect(defaultRenderCap(640, { query: "", lengthRange: "any", hideSeen: false }, 48)).toBeGreaterThanOrEqual(60);
    expect(defaultRenderCap(640, { query: "red", lengthRange: "any", hideSeen: false }, 48)).toBe(48);
    expect(defaultRenderCap(0, { query: "", lengthRange: "any", hideSeen: false }, 48)).toBe(48);
  });

  it("sameSavedRecord compares all persisted fields", () => {
    const a = savedRecordFor("a1", 7, { listId: 9, sort: "oldest", type: "video", scrollTop: 320 });
    expect(sameSavedRecord(a, { ...a })).toBe(true);
    expect(sameSavedRecord(a, { ...a, scrollTop: 321 })).toBe(false);
    expect(sameSavedRecord(a, { ...a, scope: "a1:8" })).toBe(false);
    expect(sameSavedRecord(null, a)).toBe(false);
  });

  it.each<[string, Parameters<typeof scrollRestoreStep>[0], ScrollRestoreDecision]>([
    ["no target", { target: 0, currentScrollTop: 0, renderedLen: 40, visibleLen: 40, hasMore: true, isFetching: false, isFetchingNextPage: false, pagesLoaded: 0 }, "done"],
    ["reached target", { target: 640, currentScrollTop: 635, renderedLen: 60, visibleLen: 120, hasMore: true, isFetching: false, isFetchingNextPage: false, pagesLoaded: 0 }, "done"],
    ["more local items to mount", { target: 1200, currentScrollTop: 500, renderedLen: 48, visibleLen: 96, hasMore: true, isFetching: false, isFetchingNextPage: false, pagesLoaded: 0 }, "expandCap"],
    ["page 1 clamped with hasMore → load next page", { target: 1600, currentScrollTop: 500, renderedLen: 40, visibleLen: 40, hasMore: true, isFetching: false, isFetchingNextPage: false, pagesLoaded: 0 }, "loadMore"],
    ["fetch in flight → wait", { target: 1600, currentScrollTop: 500, renderedLen: 40, visibleLen: 40, hasMore: true, isFetching: false, isFetchingNextPage: true, pagesLoaded: 1 }, "wait"],
    ["hit max restore pages cap → stop", { target: 9000, currentScrollTop: 1500, renderedLen: 240, visibleLen: 240, hasMore: true, isFetching: false, isFetchingNextPage: false, pagesLoaded: 6 }, "done"],
    ["vault exhausted → stop", { target: 9000, currentScrollTop: 500, renderedLen: 40, visibleLen: 40, hasMore: false, isFetching: false, isFetchingNextPage: false, pagesLoaded: 0 }, "done"],
  ])("scrollRestoreStep: %s → %s", (_n, input, want) => {
    expect(scrollRestoreStep(input)).toBe(want);
  });

  it("capForIndex rounds up by step and clamps to visible length", () => {
    expect(capForIndex(48, 48, 120)).toBe(96);
    expect(capForIndex(99, 48, 100)).toBe(100);
    expect(capForIndex(0, 48, 10)).toBe(10);
  });
});
