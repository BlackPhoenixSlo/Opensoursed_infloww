import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { loadDraft, saveDraft } from "./ofMirrorPostDraft";
import { lastGoodKey, selectionOf, shownFor } from "./ofMirrorStatsLastGood";

let qc: QueryClient;

beforeEach(() => {
  qc = new QueryClient();
  sessionStorage.clear();
});

afterEach(() => {
  qc.clear();
  sessionStorage.clear();
});

function seedQuery(accountId: string, route: string, selection: string, data: unknown, updatedAt: number, paged = false) {
  const queryKey = paged ? ["of-mirror-data", accountId, route, "pages"] : ["of-mirror-data", accountId, route];
  qc.getQueryCache().build(qc, { queryKey, meta: { selection } }).setData(data, { updatedAt, manual: true });
}

describe("lastGoodKey", () => {
  it.each([
    ["a1", "30d", "/api/of/v2/users/me/stats/overview?by=story&start=2026-10-19&end=2026-11-18", "a1|30d|/api/of/v2/users/me/stats/overview?by=story"],
    ["a1", "30d", "/api/of/v2/users/me/stats/overview?end=2026-11-19&by=story&start=2026-10-20", "a1|30d|/api/of/v2/users/me/stats/overview?by=story"],
    ["a1", "7d", "/api/of/v2/payouts/transactions?startDate=x&limit=10&endDate=y", "a1|7d|/api/of/v2/payouts/transactions?limit=10"],
    ["a1", "7d", "/api/of/v2/streaks/top", "a1|7d|/api/of/v2/streaks/top?"],
    [null, "7d", "/x", null],
    ["a1", "7d", null, null],
  ])("%s %s %s", (acct, period, route, want) => expect(lastGoodKey(acct, period, route)).toBe(want));

  it("keeps Creators, periods and picks apart", () => {
    const k = (a: string, p: string, by: string) => lastGoodKey(a, p, `/r?by=${by}&start=1&end=2`);
    expect(new Set([k("a", "30d", "tips"), k("b", "30d", "tips"), k("a", "7d", "tips"), k("a", "30d", "views")]).size).toBe(4);
  });

  it("Statements' first page: its clock-made marker does not move the key; a later page's marker does", () => {
    const first = (m: number) => lastGoodKey("a", "d30", `/api/of/v2/payouts/transactions?limit=10&startDate=2026-10-23+00%3A00%3A00&marker=${m}`);
    expect(first(1763800000)).toBe(first(1763800060));
    const later = (m: number) => lastGoodKey("a", "d30", `/api/of/v2/payouts/transactions?limit=10&offset=10&marker=${m}`);
    expect(later(1)).not.toBe(later(2));
  });

  it("Activity Streak: the calendar month it reads is part of the key (October's failed read never recalls November)", () => {
    const streaks = (start: string, end: string) => lastGoodKey("a", "d30", `/api/of/v2/streaks?${new URLSearchParams({ start, end })}`);
    expect(streaks("2026-10-01 00:00:00", "2026-10-31 23:59:59")).not.toBe(streaks("2026-11-01 00:00:00", "2026-11-22 08:00:00"));
    expect(streaks("2026-11-01 00:00:00", "2026-11-22 08:00:00")).toBe(streaks("2026-11-01 00:00:00", "2026-11-22 08:05:00"));
  });
});

describe("selectionOf", () => {
  it.each([
    ["this month in October vs November: different selections", { key: "m0", startApi: "2026-10-01 00:00:00" }, { key: "m0", startApi: "2026-11-01 00:00:00" }, false],
    ["this month, same month: one selection", { key: "m0", startApi: "2026-11-01 00:00:00" }, { key: "m0", startApi: "2026-11-01 00:00:00" }, true],
    ["a rolling window stays its key", { key: "d30", startApi: "2026-10-01 00:00:00" }, { key: "d30", startApi: "2026-10-02 00:00:00" }, true],
  ] as const)("%s", (_n, a, b, same) => expect(selectionOf(a) === selectionOf(b)).toBe(same));
});

describe("shownFor", () => {
  const prevRoute = "/r?start=2026-10-19&end=2026-11-18";
  const nextRoute = "/r?start=2026-10-20&end=2026-11-19";

  it.each([
    ["a good read: its data, no mark", { data: { n: 1 }, failed: false, at: 10 }, false, { data: { n: 1 }, asOf: null }],
    ["still loading: nothing", { data: undefined, failed: false, at: 0 }, false, { data: undefined, asOf: null }],
    ["a failed re-read keeps its own data", { data: { n: 2 }, failed: true, at: 20 }, true, { data: { n: 2 }, asOf: 20 }],
    ["a failed rolling-window read recalls the freshest cached RQ answer", { data: undefined, failed: true, at: 0 }, true, { data: { n: 1 }, asOf: 10 }],
    ["never a good read: blank", { data: undefined, failed: true, at: 0 }, false, { data: undefined, asOf: null }],
  ])("%s", (_name, r, hasPrev, want) => {
    if (hasPrev) seedQuery("a", prevRoute, "30d", { n: 1 }, 10);
    expect(shownFor(qc, "a", "30d", nextRoute, r)).toEqual(want);
  });

  it("keeps periods apart and picks the freshest matching RQ query", () => {
    seedQuery("a", "/r?start=2026-11-11&end=2026-11-18", "7d", { n: 99 }, 50);
    seedQuery("a", "/r?start=2026-10-18&end=2026-11-17", "30d", { n: 1 }, 10);
    seedQuery("a", prevRoute, "30d", { n: 2 }, 30);
    expect(shownFor(qc, "a", "30d", nextRoute, { data: undefined, failed: true, at: 0 })).toEqual({ data: { n: 2 }, asOf: 30 });
  });

  it("projects paged queries only from the pages cache slot", () => {
    seedQuery("a", prevRoute, "30d", { n: 1 }, 50, false);
    seedQuery("a", prevRoute, "30d", { pages: [{ list: [{ id: 7 }] }] }, 25, true);
    const project = (raw: unknown) => ({ count: ((raw as { pages: { list: unknown[] }[] }).pages[0]?.list.length ?? 0) });
    expect(shownFor(qc, "a", "30d", nextRoute, { data: undefined, failed: true, at: 0 }, project)).toEqual({ data: { count: 1 }, asOf: 25 });
  });

  it("a refused read (401/403/404: permanent) clears matching RQ entries and never shows stale data", () => {
    seedQuery("a", prevRoute, "30d", { n: 1 }, 10);
    expect(shownFor(qc, "a", "30d", nextRoute, { data: { n: 1 }, failed: true, at: 10, permanent: true })).toEqual({ data: undefined, asOf: null });
    expect(shownFor(qc, "a", "30d", nextRoute, { data: undefined, failed: true, at: 0 })).toEqual({ data: undefined, asOf: null });
  });

  it("an identity switch (qc.clear()) forgets every cached answer without an extra store", () => {
    seedQuery("a", prevRoute, "30d", { n: 1 }, 10);
    qc.clear();
    expect(shownFor(qc, "a", "30d", nextRoute, { data: undefined, failed: true, at: 0 })).toEqual({ data: undefined, asOf: null });
  });

  it("simulated crash/reload starts with an empty QueryClient, recovers on refetch, and keeps a never-lose OF mirror post draft", () => {
    saveDraft(sessionStorage, "a", { text: "post draft survives crash", tagged_users: [], media_files: [], thumbs: [] });
    seedQuery("a", prevRoute, "30d", { n: 1 }, 10);

    const reloaded = new QueryClient();
    expect(shownFor(reloaded, "a", "30d", nextRoute, { data: undefined, failed: true, at: 0 })).toEqual({ data: undefined, asOf: null });
    expect(shownFor(reloaded, "a", "30d", nextRoute, { data: { n: 2 }, failed: false, at: 20 })).toEqual({ data: { n: 2 }, asOf: null });
    expect(loadDraft(sessionStorage, "a").text).toBe("post draft survives crash");
    reloaded.clear();
  });
});
