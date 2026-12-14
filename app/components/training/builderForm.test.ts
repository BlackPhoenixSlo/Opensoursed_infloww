import { describe, expect, it } from "vitest";

import type { Catalog } from "@/lib/training";
import {
  canSaveFan, canSaveScenario, fanPayload, fanReducer, fanStart, scenarioPayload, scenarioReducer, scenarioStart,
} from "./builderForm";

const catalog = {
  sliders: [
    { id: "price_sensitivity", label: "Price", min: 1, max: 5, default: 3 },
    { id: "budget", label: "Budget", min: 1, max: 5, default: 3 },
  ],
  fan_types: [
    { id: "big_spender", label: "Big spender", blurb: "Has money." },
    { id: "custom_kev", label: "Kev", blurb: "", custom: true,
      fan: { id: "custom_kev", label: "Kev", blurb: "b", about: "a", style: "s", wants: "w", name: "kev", dials: { budget: 5 } } },
  ],
} as unknown as Catalog;

describe("fan builder", () => {
  it.each([
    ["blank uses default dials", fanStart(catalog, null).dials, { price_sensitivity: 3, budget: 3 }],
    ["built-in copy keeps its blurb", fanStart(catalog, "big_spender").blurb, "Has money."],
    ["custom copy has no id (a new fan)", fanStart(catalog, "custom_kev").id, undefined],
    ["custom copy keeps its dials", fanStart(catalog, "custom_kev").dials, { budget: 5 }],
    ["custom copy is renamed", fanStart(catalog, "custom_kev").label, "Kev copy"],
  ])("%s", (_, got, want) => expect(got).toEqual(want));

  it("needs a type name, his name and who he is", () => {
    let f = fanStart(catalog, null);
    expect(canSaveFan(f)).toBe(false);
    f = fanReducer(f, { type: "field", key: "label", value: "Gym bro" });
    f = fanReducer(f, { type: "field", key: "name", value: "tyler" });
    expect(canSaveFan(f)).toBe(false);
    f = fanReducer(f, { type: "field", key: "about", value: "24, lifts, cheap" });
    f = fanReducer(f, { type: "dial", id: "budget", value: 1 });
    expect(canSaveFan(f)).toBe(true);
    expect(fanPayload(f)).toEqual({
      label: "Gym bro", blurb: "24, lifts, cheap", about: "24, lifts, cheap", style: "", wants: "", name: "tyler",
      dials: { price_sensitivity: 3, budget: 1 },
    });
  });

  it("refuses an over-long name", () => {
    const f = { ...fanStart(catalog, null), label: "x".repeat(41), name: "a", about: "b" };
    expect(canSaveFan(f)).toBe(false);
  });
});

describe("scenario builder", () => {
  it("needs a name and what it tests; sends the twist and fan", () => {
    let s = scenarioStart(catalog);
    expect(canSaveScenario(s)).toBe(false);
    s = scenarioReducer(s, { type: "field", key: "label", value: "Birthday ask" });
    s = scenarioReducer(s, { type: "field", key: "goal", value: "Sell without discounting." });
    s = scenarioReducer(s, { type: "field", key: "twist", value: "objections" });
    s = scenarioReducer(s, { type: "field", key: "opening_line", value: "its my bday, gift?" });
    expect(canSaveScenario(s)).toBe(true);
    expect(scenarioPayload(s)).toEqual({
      label: "Birthday ask", blurb: "Sell without discounting.", goal: "Sell without discounting.",
      opening_line: "its my bday, gift?", twist: "objections", fan_type: "big_spender",
    });
  });
});
