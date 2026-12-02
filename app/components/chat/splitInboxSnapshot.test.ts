import { expect, it } from "vitest";
import { initialSnapshot, splitInboxSnapshotReducer } from "./splitInboxSnapshot";
import type { Stored } from "./splitInboxForm";

const stored: Stored = new Map();

it.each([
  [initialSnapshot, { type: "loaded", stored }, { stored, round: 0 }],
  [{ stored, round: 0 }, { type: "reload" }, { stored: null, round: 1 }],
  [{ stored: null, round: 1 }, { type: "loaded", stored }, { stored, round: 1 }],
] as const)("reduces %j with %j", (state, action, expected) => {
  expect(splitInboxSnapshotReducer(state, action)).toEqual(expected);
});
