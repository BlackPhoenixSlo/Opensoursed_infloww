import { describe, expect, it } from "vitest";

import type { RosterCount } from "@/hooks/useRosterCounts";
import { keepCounts, type CountsByCell } from "./rosterMerge";

const c = (unread: number): RosterCount => ({ unread, owe_reply: 0 });
type Case = {
  name: string; reads: { cell: string; counts?: Record<string, RosterCount> }[];
  last?: CountsByCell; lastCounts?: Record<string, RosterCount>; byCell: CountsByCell; kept: Record<string, RosterCount>;
};

describe("keepCounts", () => {
  it.each<Case>([
    {
      name: "every Cell answers: nothing kept",
      reads: [{ cell: "s02", counts: { a: c(1) } }, { cell: "s03", counts: { b: c(2) } }],
      last: { s03: ["b"] },
      lastCounts: { b: c(9) },
      byCell: { s02: ["a"], s03: ["b"] },
      kept: {},
    },
    {
      name: "a failed Cell keeps its Creators' last shown counts",
      reads: [{ cell: "s02", counts: { a: c(1) } }, { cell: "s03" }],
      last: { s02: ["a"], s03: ["b"] },
      lastCounts: { a: c(5), b: c(3) },
      byCell: { s02: ["a"], s03: ["b"] },
      kept: { b: c(3) },
    },
    {
      name: "a failed Cell with no previous answer stays unknown",
      reads: [{ cell: "s02", counts: { a: c(1) } }, { cell: "s03" }],
      byCell: { s02: ["a"] },
      kept: {},
    },
    {
      name: "a Cell gone from the map drops its counts",
      reads: [{ cell: "s02", counts: { a: c(1) } }],
      last: { s03: ["b"] },
      lastCounts: { b: c(2) },
      byCell: { s02: ["a"] },
      kept: {},
    },
  ])("$name", ({ reads, last, lastCounts, byCell, kept }) => {
    expect(keepCounts(reads, last, lastCounts)).toEqual({ byCell, kept });
  });
});
