import { describe, expect, it } from "vitest";

import {
  type Action, buildFilters, INITIAL_FILTERS, pickedAccountId, salesFiltersReducer, type SalesFilterState, visibleAccounts,
} from "./salesRecordsFilters";

const run = (actions: Action[], from: SalesFilterState = INITIAL_FILTERS) => actions.reduce(salesFiltersReducer, from);
const set = (field: keyof SalesFilterState, value: string): Action => ({ type: "set", field, value });

const ACCOUNTS = [{ id: "1" }, { id: "2" }, { id: "3" }];
const PROFILES = { "1": { tag: "VIP" }, "2": { tag: "VIP" }, "3": { tag: "New" }, "9": { tag: "Gone" } };

describe("salesFiltersReducer", () => {
  it.each<[string, Action[], Partial<SalesFilterState>]>([
    ["default shows every sale", [], { assigned: "" }],
    ["switch off keeps assigned only", [{ type: "showUnassigned", on: false }], { assigned: "assigned" }],
    ["switch back on shows every sale again", [set("assigned", "unassigned"), { type: "showUnassigned", on: true }], { assigned: "" }],
    ["set one field leaves the rest", [set("tag", "VIP"), set("kind", "tip")], { tag: "VIP", kind: "tip", accountId: "" }],
    ["reset clears everything", [set("tag", "VIP"), set("accountId", "1"), set("employeeId", "7"), { type: "reset" }], INITIAL_FILTERS],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toMatchObject(want);
  });

  it("setting an unchanged value keeps the same state object", () => {
    const s = run([set("kind", "tip")]);
    expect(salesFiltersReducer(s, set("kind", "tip"))).toBe(s);
  });
});

describe("buildFilters", () => {
  it.each<[string, Partial<SalesFilterState>, string[] | null]>([
    ["no tag, no creator: every creator (no account filter)", {}, []],
    ["picked creator", { accountId: "3" }, ["3"]],
    ["tag: its creators", { tag: "VIP" }, ["1", "2"]],
    ["tag + creator inside it", { tag: "VIP", accountId: "2" }, ["2"]],
    ["tag + creator outside it falls back to the tag", { tag: "VIP", accountId: "3" }, ["1", "2"]],
    ["tag with no reported creator: nothing to ask", { tag: "Gone" }, null],
    ["tag with no reported creator, stale creator picked: still nothing", { tag: "Gone", accountId: "1" }, null],
  ])("%s", (_name, partial, want) => {
    const got = buildFilters({ ...INITIAL_FILTERS, ...partial }, ACCOUNTS, PROFILES);
    expect(got && got.accountIds).toEqual(want);
  });

  it("carries employee, kind and assigned through", () => {
    expect(buildFilters({ ...INITIAL_FILTERS, employeeId: "group:4", kind: "tip", assigned: "unassigned" }, ACCOUNTS, PROFILES))
      .toEqual({ accountIds: [], employeeId: "group:4", kind: "tip", assigned: "unassigned" });
  });

  it("creator picker lists the tag's creators and drops a pick outside them", () => {
    const s = { ...INITIAL_FILTERS, tag: "New", accountId: "1" };
    const shown = visibleAccounts(s, ACCOUNTS, PROFILES);
    expect(shown).toEqual([{ id: "3" }]);
    expect(pickedAccountId(s, shown)).toBe("");
  });
});
