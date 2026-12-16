import { describe, expect, it } from "vitest";

import {
  INSIGHTS_BLOCKS, parse, reorder, show, toggle, view, type InsightsBlockId, type Layout,
} from "./insightsLayout";

const stored = (v: unknown) => JSON.stringify(v);
const ALL = [...INSIGHTS_BLOCKS];
const INFLOWW: InsightsBlockId[] = ["spending", "subscription", "profile", "lists", "notes"];

describe("insights layout", () => {
  it.each<[string, string | null, InsightsBlockId | null, InsightsBlockId[], InsightsBlockId[]]>([
    ["no stored layout shows only Infloww's cards, in Infloww order", null, null, INFLOWW, []],
    ["an unreadable layout falls back to the default", "{nope", null, INFLOWW, []],
    ["an empty object falls back to the default", "{}", null, INFLOWW, []],
    ["unknown ids are dropped", stored({ order: ["gone", "lists", "spending"], hidden: ["gone"], seen: ALL }), null,
      ["lists", "spending", "subscription", "profile", "notes", "org", "fan", "massExclude", "unsoldPpvs", "fanExtras"],
      ["aiProfile", "personaClaims"]],
    ["a withheld id is neither shown nor offered", stored({ order: [], hidden: [], seen: ALL }), "unsoldPpvs",
      ["spending", "subscription", "profile", "lists", "notes", "org", "fan", "massExclude", "fanExtras"],
      ["aiProfile", "personaClaims"]],
    ["an id missing from seen takes its default: fanExtras stays hidden, fan shows as seen",
      stored({ order: [], hidden: [], seen: ALL.filter((id) => id !== "fanExtras") }), null,
      ["spending", "subscription", "profile", "lists", "notes", "org", "fan", "massExclude", "unsoldPpvs"],
      ["aiProfile", "personaClaims"]],
    ["a layout with no seen keeps defaults for every id", stored({ order: [], hidden: [] }), null, INFLOWW, []],
  ])("%s", (_name, raw, withheld, insights, notes) => {
    const v = view(parse(raw), withheld);
    expect(v.shown).toEqual(insights);
    expect(v.notes).toEqual(notes);
    if (withheld) expect(v.menu.map((m) => m.id)).not.toContain(withheld);
  });

  it("the menu lists every block with its check state", () => {
    const menu = view(parse(null), null).menu;
    expect(menu.map((m) => m.id)).toEqual(ALL);
    expect(menu.filter((m) => m.on).map((m) => m.id)).toEqual(INFLOWW);
  });

  it.each<[string, InsightsBlockId, boolean]>([
    ["toggle shows a hidden block", "fan", true],
    ["toggle hides a shown block", "lists", false],
    ["toggle shows a Notes-tab block", "aiProfile", true],
  ])("%s", (_name, id, on) => {
    const next = toggle(parse(null), id);
    expect(view(next, null).menu.find((m) => m.id === id)!.on).toBe(on);
    expect(next.seen).toContain(id);
    expect(view(toggle(next, id), null).menu.find((m) => m.id === id)!.on).toBe(!on);
  });

  it("toggle's result round-trips through storage and records every known id as seen", () => {
    const next = toggle(parse(stored({ order: [], hidden: [], seen: ["spending"] })), "fan");
    expect(new Set(next.seen)).toEqual(new Set(ALL));
    expect(parse(JSON.stringify(next))).toEqual(next);
  });

  it("show only ever shows", () => {
    const base = parse(null);
    expect(view(show(base, "org"), null).shown).toContain("org");
    expect(show(base, "notes")).toBe(base);
  });

  it("reorder moves only the listed shown ids and keeps hidden and withheld slots", () => {
    const base: Layout = parse(stored({ order: [], hidden: ["org"], seen: ALL }));
    const shown = view(base, "unsoldPpvs").shown;
    const next = reorder(base, [shown[1], shown[0], ...shown.slice(2)]);
    expect(next.order.slice(0, 2)).toEqual(["subscription", "spending"]);
    expect(next.order.indexOf("org")).toBe(base.order.indexOf("org"));
    expect(next.order.indexOf("unsoldPpvs")).toBe(base.order.indexOf("unsoldPpvs"));
  });

  it.each<[string, string | null]>([
    ["reorder on a fresh layout records every known id as seen", null],
    ["reorder on a partly seen layout records every known id as seen", stored({ order: [], hidden: [], seen: ["spending"] })],
  ])("%s", (_name, raw) => {
    const base = parse(raw);
    const shown = view(base, null).shown;
    const next = reorder(base, [shown[1], shown[0], ...shown.slice(2)]);
    expect(new Set(next.seen)).toEqual(new Set(ALL));
    expect(next.hidden).toEqual(base.hidden);
    expect(parse(JSON.stringify(next))).toEqual(next);
  });
});
