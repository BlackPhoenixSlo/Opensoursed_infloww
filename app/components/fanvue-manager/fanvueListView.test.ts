import { describe, expect, it } from "vitest";

import { fanvueListView, loadedPages, pageOffsets, RANGE_REFUSAL, rangeRefusal, rangeValid, type ListAction, type ListView, type LoadedState } from "./fanvueListView";
import { buildMassQuery, MASS_INITIAL, MASS_PAGE, MASS_STATE, massMore, massState, type MassState, type MassView } from "./massMessagesView";
import { buildQueueQuery, queueInitial, type QueueView } from "./queueView";

type V = ListView<"a" | "b", "all" | "x", "newest" | "oldest">;
const base: V = { tab: "a", filter: "all", search: "", sort: "newest", range: null, cursor: 40 };
const R = { from: "2026-11-01", to: "2026-11-30" };

describe("fanvueListView", () => {
  const cases: [string, ListAction<V>, Partial<V>][] = [
    ["setTab", { type: "setTab", tab: "b" }, { tab: "b", cursor: null }],
    ["setFilter", { type: "setFilter", filter: "x" }, { filter: "x", cursor: null }],
    ["setSearch", { type: "setSearch", search: "hi" }, { search: "hi", cursor: null }],
    ["setSort", { type: "setSort", sort: "oldest" }, { sort: "oldest", cursor: null }],
    ["setRange", { type: "setRange", range: R }, { range: R, cursor: null }],
    ["setRange null", { type: "setRange", range: null }, { cursor: null }],
    ["same tab still clears cursor", { type: "setTab", tab: "a" }, { cursor: null }],
    ["more", { type: "more", cursor: 60 }, { cursor: 60 }],
    ["reset", { type: "reset", to: { ...base, tab: "b", cursor: 20 } }, { tab: "b", cursor: null }],
  ];
  it.each(cases)("%s", (_n, action, want) => {
    expect(fanvueListView(base, action)).toEqual({ ...base, ...want });
  });

  it("every action but more clears the cursor", () => {
    for (const [, action] of cases) {
      const got = fanvueListView(base, action);
      expect(got.cursor === null).toBe(action.type !== "more");
    }
  });

  it("no-op keeps identity when cursor is already clear", () => {
    const s: V = { ...base, cursor: null, range: R };
    expect(fanvueListView(s, { type: "setTab", tab: "a" })).toBe(s);
    expect(fanvueListView(s, { type: "setRange", range: { ...R } })).toBe(s);
    expect(fanvueListView(base, { type: "more", cursor: 40 })).toBe(base);
  });
});

describe("rangeRefusal", () => {
  it.each([
    [null, null],
    [R, null],
    [{ from: "2026-11-05", to: "2026-11-05" }, null],
    [{ from: "2025-11-05", to: "2026-11-05" }, null],
    [{ from: "2025-11-05", to: "2026-11-06" }, RANGE_REFUSAL.span],
    [{ from: "2026-11-06", to: "2026-11-05" }, RANGE_REFUSAL.reversed],
    [{ from: "", to: "2026-11-05" }, RANGE_REFUSAL.partial],
    [{ from: "2026-02-30", to: "2026-03-05" }, RANGE_REFUSAL.partial],
    [{ from: "9999-12-01", to: "9999-12-31" }, null],
  ])("%j → %s", (range, want) => {
    expect(rangeRefusal(range)).toBe(want);
    expect(rangeValid(range)).toBe(want === null);
  });
});

describe("pageOffsets", () => {
  it.each([
    [null, [0]],
    [0, [0]],
    [20, [0, 20]],
    [60, [0, 20, 40, 60]],
  ])("cursor %s", (cursor, want) => {
    expect(pageOffsets(cursor, 20)).toEqual(want);
  });
});

describe("buildMassQuery", () => {
  const st = (view: MassView, loaded = 1): MassState => ({ view, loaded });
  it.each<[string, MassState, ReturnType<typeof buildMassQuery>]>([
    ["initial", MASS_STATE, [{ limit: MASS_PAGE, offset: 0 }]],
    ["every loaded page", st(MASS_INITIAL, 3), [0, 20, 40].map((offset) => ({ limit: MASS_PAGE, offset }))],
    ["the cursor alone does not widen the read", st({ ...MASS_INITIAL, cursor: 40 }), [{ limit: MASS_PAGE, offset: 0 }]],
    ["valid range", st({ ...MASS_INITIAL, range: R }, 2), [0, 20].map((offset) => ({ limit: MASS_PAGE, offset }))],
    ["refused range sends no read", st({ ...MASS_INITIAL, range: { from: "2026-12-01", to: "2026-11-01" } }, 2), null],
    ["over a year", st({ ...MASS_INITIAL, range: { from: "2024-01-01", to: "2026-01-01" } }), null],
  ])("%s", (_n, s, want) => {
    expect(buildMassQuery(s)).toEqual(want);
  });

  it("is pure", () => {
    const s = st(MASS_INITIAL, 2);
    const copy = structuredClone(s);
    expect(buildMassQuery(s)).toEqual(buildMassQuery(s));
    expect(s).toEqual(copy);
  });
});

describe("massState", () => {
  const two: MassState = { view: { ...MASS_INITIAL, cursor: MASS_PAGE }, loaded: 2 };
  it.each<[string, ListAction<MassView>, Partial<MassView>, number]>([
    ["filter clears the cursor, keeps loaded pages", { type: "setFilter", filter: "sent" }, { filter: "sent", cursor: null }, 2],
    ["sort clears the cursor, keeps loaded pages", { type: "setSort", sort: "oldest" }, { sort: "oldest", cursor: null }, 2],
    ["range clears the cursor, keeps loaded pages", { type: "setRange", range: R }, { range: R, cursor: null }, 2],
    ["more widens", massMore(two), { cursor: 2 * MASS_PAGE }, 3],
    ["an older more never shrinks", { type: "more", cursor: 0 }, { cursor: 0 }, 2],
    ["search is server-side and drops pages", { type: "setSearch", search: "hi" }, { search: "hi", cursor: null }, 1],
    ["reset drops pages", { type: "reset", to: MASS_INITIAL }, { cursor: null }, 1],
  ])("%s", (_n, action, view, loaded) => {
    expect(massState(two, action)).toEqual({ view: { ...two.view, ...view }, loaded });
  });

  it("the view part is exactly the shared reducer", () => {
    for (const a of [{ type: "setFilter", filter: "sent" }, { type: "setSort", sort: "oldest" }, { type: "setRange", range: R }] as ListAction<MassView>[]) {
      expect(massState(two, a).view).toEqual(fanvueListView(two.view, a));
    }
  });

  it("more after a filter change asks for the page past the loaded ones", () => {
    const filtered = massState(two, { type: "setFilter", filter: "sent" });
    expect(massMore(filtered)).toEqual({ type: "more", cursor: 2 * MASS_PAGE });
    expect(buildMassQuery(massState(filtered, massMore(filtered)))).toHaveLength(3);
  });

  it("no-op keeps identity", () => {
    const s: MassState = { view: { ...MASS_INITIAL, range: R }, loaded: 2 };
    expect(massState(s, { type: "setFilter", filter: "all" })).toBe(s);
    expect(massState(s, { type: "setRange", range: { ...R } })).toBe(s);
  });

  it("filter change keeps the same page requests", () => {
    expect(buildMassQuery(massState(two, { type: "setFilter", filter: "scheduled" }))).toEqual(buildMassQuery(two));
  });
});

describe("loadedPages", () => {
  type V = ListView<null, "a" | "b", "x" | "y">;
  const init: V = { tab: null, filter: "a", search: "", sort: "x", range: null, cursor: null };
  const { reducer, build, more } = loadedPages<V>(10, ["setFilter"]);
  const three: LoadedState<V> = { view: { ...init, cursor: 20 }, loaded: 3 };

  it.each<[string, ListAction<V>, number]>([
    ["a client-only action keeps the loaded pages", { type: "setFilter", filter: "b" }, 3],
    ["any other action drops back to one page", { type: "setSort", sort: "y" }, 1],
    ["more widens to the page holding the cursor", { type: "more", cursor: 30 }, 4],
    ["an older more never shrinks", { type: "more", cursor: 0 }, 3],
    ["reset drops back to one page", { type: "reset", to: init }, 1],
  ])("%s", (_n, a, loaded) => {
    expect(reducer(three, a)).toEqual({ view: fanvueListView(three.view, a), loaded });
  });

  it("build asks for every loaded page at the page size; more asks for the next one", () => {
    expect(build(three)).toEqual([0, 10, 20].map((offset) => ({ limit: 10, offset })));
    expect(more(three)).toEqual({ type: "more", cursor: 30 });
    expect(build(reducer(three, more(three)))).toHaveLength(4);
  });

  it("no-op keeps identity", () => {
    const s: LoadedState<V> = { view: init, loaded: 2 };
    expect(reducer(s, { type: "setFilter", filter: "a" })).toBe(s);
  });
});

describe("buildQueueQuery", () => {
  const nov = queueInitial("2026-11");
  it.each<[string, QueueView, ReturnType<typeof buildQueueQuery>]>([
    ["all", nov, {
      schedules: { publish_date: "2026-11-01", publish_date_end: "2026-11-30", time_zone: "UTC", limit: 50, mass_limit: 250 },
      massMessages: { limit: 50, maxPages: 5 },
    }],
    ["posts shares the calendar query and skips the mass fallback", { ...nov, filter: "posts" }, {
      schedules: { publish_date: "2026-11-01", publish_date_end: "2026-11-30", time_zone: "UTC", limit: 50, mass_limit: 250 },
      massMessages: null,
    }],
    ["february leap", queueInitial("2028-02"), {
      schedules: { publish_date: "2028-02-01", publish_date_end: "2028-02-29", time_zone: "UTC", limit: 50, mass_limit: 250 },
      massMessages: { limit: 50, maxPages: 5 },
    }],
    ["refused range", { ...nov, range: { from: "2026-11-30", to: "2026-11-01" } }, null],
    ["no range", { ...nov, range: null }, null],
  ])("%s", (_n, v, want) => {
    expect(buildQueueQuery(v, "UTC")).toEqual(want);
  });
});
