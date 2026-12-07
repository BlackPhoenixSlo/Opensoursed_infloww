import { describe, expect, it } from "vitest";

import type { CreatorWatch } from "@/hooks/useRosterCounts";
import { NOBODY_WATCHING_AFTER_MS as N, NO_MARK, watchMark } from "./watchMark";

const NOW = 1_800_000_000_000;
const old = NOW - N;

describe("watchMark", () => {
  it.each<[string, CreatorWatch | undefined, number | undefined, { nobody: boolean; noChatter: boolean }]>([
    ["unknown (Cell did not answer)", undefined, NOW, NO_MARK],
    ["none, a fan waited N min", { state: "none", waiting_since: old }, NOW, { nobody: true, noChatter: false }],
    ["none, waited just under N", { state: "none", waiting_since: old + 1 }, NOW, NO_MARK],
    ["none, nobody waiting", { state: "none" }, NOW, NO_MARK],
    ["badges-only tabs reach it", { state: "badges", waiting_since: old }, NOW, NO_MARK],
    ["open somewhere", { state: "open", waiting_since: old }, NOW, NO_MARK],
    ["no server now", { state: "none", waiting_since: old }, undefined, NO_MARK],
    ["no chatter, open", { state: "open", no_chatter: true }, NOW, { nobody: false, noChatter: true }],
    ["both", { state: "none", waiting_since: old, no_chatter: true }, NOW, { nobody: true, noChatter: true }],
  ])("%s", (_n, w, now, want) => expect(watchMark(w, now)).toEqual(want));
});
