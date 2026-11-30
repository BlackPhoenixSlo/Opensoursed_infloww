import { describe, expect, it } from "vitest";

import { inboxGroupStorageKey, parseInboxGroupPicks, withInboxGroup } from "./inboxGroupPicks";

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

it("keys per employee", () => {
  expect(inboxGroupStorageKey("7")).toBe("chatterly:inboxGroup:7");
});
