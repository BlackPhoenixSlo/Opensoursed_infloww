import { describe, expect, it } from "vitest";

import type { Assignment, Catalog } from "@/lib/training";
import {
  buildAssignPayload, buildLivePayload, canSubmit, drillFormReducer, drillStart, type DrillAction, type DrillForm,
} from "./drillForm";

const catalog = {
  scenarios: [{ id: "cold", label: "Cold" }],
  situations: [{ id: "big", label: "Big", options: [{ scenario: "s1", fan_type: "f1", label: "x", real: false }] }],
} as unknown as Catalog;
const bare = { scenarios: [{ id: "cold", label: "Cold" }] } as unknown as Catalog;
const recheck = { id: 4, scenario: "s9", fan_type: null, meter_hidden: true, score_total: 50 } as unknown as Assignment;
const run = (a: DrillAction[], from: DrillForm) => a.reduce(drillFormReducer, from);

describe("drill form", () => {
  it.each<[string, DrillForm, DrillForm]>([
    ["first situation", drillStart(catalog), { scenario: "s1", fanType: "f1", hidden: false, note: "" }],
    ["no situations: first scenario, no fan", drillStart(bare), { scenario: "cold", fanType: null, hidden: false, note: "" }],
    ["recheck copies the drill", drillStart(catalog, recheck), { scenario: "s9", fanType: null, hidden: true, note: "" }],
  ])("start: %s", (_n, got, want) => expect(got).toEqual(want));

  it("situation sets scenario and fan together", () => {
    const f = run([{ type: "situation", scenario: "s2", fanType: null }], drillStart(catalog));
    expect([f.scenario, f.fanType]).toEqual(["s2", null]);
  });

  it.each<[string, DrillAction[], boolean, ReturnType<typeof buildAssignPayload>]>([
    ["defaults", [], true, { trainee_key: "c1", scenario: "s1", fan_type: "f1", meter_hidden: false, note: undefined, recheck_of: null }],
    ["meter off + trimmed note", [{ type: "hidden", value: true }, { type: "note", value: "  slow down " }], true,
      { trainee_key: "c1", scenario: "s1", fan_type: "f1", meter_hidden: true, note: "slow down", recheck_of: null }],
    ["blank note dropped", [{ type: "note", value: "   " }], true,
      { trainee_key: "c1", scenario: "s1", fan_type: "f1", meter_hidden: false, note: undefined, recheck_of: null }],
    ["no scenario", [{ type: "situation", scenario: "", fanType: null }], false, null],
  ])("assign: %s", (_n, actions, ok, want) => {
    const f = run(actions, drillStart(catalog));
    expect(canSubmit(f)).toBe(ok);
    expect(buildAssignPayload(f, "c1")).toEqual(want);
  });

  it("assign carries the recheck id", () => {
    expect(buildAssignPayload(drillStart(catalog, recheck), "c1", recheck)?.recheck_of).toBe(4);
  });

  it.each<[string, DrillForm, ReturnType<typeof buildLivePayload>]>([
    ["with fan", drillStart(catalog), { scenario: "s1", fan_type: "f1", live_for: "c1" }],
    ["no fan", drillStart(bare), { scenario: "cold", live_for: "c1" }],
    ["no scenario", { ...drillStart(bare), scenario: "" }, null],
  ])("live: %s", (_n, f, want) => expect(buildLivePayload(f, "c1")).toEqual(want));
});
