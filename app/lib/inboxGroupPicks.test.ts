import { describe, expect, it } from "vitest";

import { accountPicks, inboxGroupStorageKey, parseInboxGroupPicks, pickScopeKeys, withInboxGroup, withInboxGroups } from "./inboxGroupPicks";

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

describe("pickScopeKeys", () => {
  it.each([
    ["", [], [""]],
    ["a", ["a"], ["a"]],
    ["a,b", ["a", "b"], ["a,b", "a", "b"]],
  ] as const)("uses the saved scopes for %s", (key, accounts, want) => {
    expect(pickScopeKeys(key, accounts)).toEqual(want);
  });
});

describe("withInboxGroups", () => {
  const picks = { a: 1, "a,b": 1, c: 3 };
  it.each([
    ["sets every scope", ["a,b", "a", "b"], 2, { a: 2, "a,b": 2, b: 2, c: 3 }],
    ["null drops every scope", ["a,b", "a", "b"], null, { c: 3 }],
  ] as const)("%s", (_, keys, group, want) => {
    expect(withInboxGroups(picks, keys, group)).toEqual(want);
  });
  it("returns the same object when nothing changes", () => {
    expect(withInboxGroups(picks, ["a", "a,b"], 1)).toBe(picks);
  });
});

it("keys per employee", () => {
  expect(inboxGroupStorageKey("7")).toBe("chatterly:inboxGroup:7");
});

describe("accountPicks", () => {
  it("keeps one-Creator keys only", () => {
    expect(accountPicks({ a: 1, "a,b": 2, b: 2 })).toEqual({ a: 1, b: 2 });
  });
});
