import { describe, expect, it } from "vitest";

import { inboxGroupStorageKey, migrateLegacyPicks, parseInboxGroupPicks, withInboxGroup, withInboxGroups } from "./inboxGroupPicks";

describe("parseInboxGroupPicks", () => {
  it.each([
    [null, {}],
    ["", {}],
    ["not json", {}],
    ["[2]", {}],
    ["null", {}],
    ['{"a":2,"b":0,"c":"2","d":1.5,"e":1}', { a: 2, e: 1 }],
  ])("%s → %j", (raw, want) => {
    expect(parseInboxGroupPicks(raw)).toEqual(want);
  });
});

describe("withInboxGroup", () => {
  const picks = { a: 2 };
  it.each([
    ["sets a new scope", "b", 1, { a: 2, b: 1 }],
    ["overwrites a scope", "a", 3, { a: 3 }],
    ["null drops the scope", "a", null, {}],
    ["invalid group drops the scope", "a", 0, {}],
  ] as const)("%s", (_, key, group, want) => {
    expect(withInboxGroup(picks, key, group)).toEqual(want);
    expect(picks).toEqual({ a: 2 });
  });
  it("returns the same object when nothing changes", () => {
    expect(withInboxGroup(picks, "a", 2)).toBe(picks);
    expect(withInboxGroup(picks, "b", null)).toBe(picks);
  });
});

describe("withInboxGroups", () => {
  const picks = { a: 1, b: 2, c: 3 };
  it.each([
    ["sets each account", { a: 2, d: 1 }, { a: 2, b: 2, c: 3, d: 1 }],
    ["null drops an account", { a: null, b: null }, { c: 3 }],
    ["mixed", { a: null, c: 1 }, { b: 2, c: 1 }],
  ] as const)("%s", (_, updates, want) => {
    expect(withInboxGroups(picks, updates)).toEqual(want);
  });
  it("returns the same object when nothing changes", () => {
    expect(withInboxGroups(picks, { a: 1, d: null })).toBe(picks);
    expect(withInboxGroups(picks, {})).toBe(picks);
  });
});

describe("migrateLegacyPicks", () => {
  it.each<[string, Record<string, number>, Record<string, number>]>([
    ["legacy all-key fills accounts with no pick, then goes", { "a,b,c": 2 }, { a: 2, b: 2, c: 2 }],
    ["any account's own pick means the user picked per account since: the all-key just goes", { "a,b": 2, a: 1 }, { a: 1 }],
    ["a pick cleared in one account's view is not brought back", { "a,b": 2, b: 2 }, { b: 2 }],
    ["two legacy keys: the first fills, both go", { "a,b": 2, "b,c": 3 }, { a: 2, b: 2, c: 3 }],
    ["empty ids in a legacy key are skipped", { ",a": 1 }, { a: 1 }],
  ])("%s", (_, picks, want) => {
    expect(migrateLegacyPicks(picks)).toEqual(want);
  });
  it("returns the same object with no legacy key", () => {
    const picks = { a: 1 };
    expect(migrateLegacyPicks(picks)).toBe(picks);
  });
});

it("keys per employee", () => {
  expect(inboxGroupStorageKey("7")).toBe("chatterly:inboxGroup:7");
});
