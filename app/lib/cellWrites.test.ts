import { describe, expect, it } from "vitest";

import type { CellMap } from "@/lib/cellInbox";
import { cellFailure, copyOutcome, creatorList, relayErrorKey, mergeCopies, mergeSplitConfigs, writeByCell } from "@/lib/cellWrites";

import { RelayError } from "@/lib/relay";

const MAP: CellMap = {
  actor: "u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [
    { platform: "onlyfans", account_id: "1", cell: "s02" },
    { platform: "onlyfans", account_id: "2", cell: "s03" },
    { platform: "onlyfans", account_id: "3", cell: "s03" },
  ],
};

describe("writeByCell", () => {
  it("one write per Cell with that Cell's Creators; a failed Cell and an unplaced Creator come back not ok", async () => {
    const calls: [string, string[]][] = [];
    const results = await writeByCell(MAP, ["2", "1", "3", "2", "9"], async (cell, ids) => {
      calls.push([cell, ids]);
      if (cell === "s03") throw new Error("down");
      return ids.length;
    });
    expect(calls).toEqual([["s02", ["1"]], ["s03", ["2", "3"]]]);
    expect(results.map((r) => [r.cell, r.accounts, r.ok])).toEqual([
      ["s02", ["1"], true], ["s03", ["2", "3"], false], [null, ["9"], false],
    ]);
  });
});

describe("mergeCopies", () => {
  it.each([
    ["all Cells answer", [true, true], { copied: 5, skipped: 1, media_dropped: 1 }, [2, 3]],
    ["a down Cell is listed, its counts are not summed", [true, false], { copied: 2, skipped: 1, media_dropped: 0 }, [2, null]],
  ] as const)("%s", (_n, oks, total, perCell) => {
    const values = [{ copied: 2, skipped: 1, media_dropped: 0 }, { copied: 3, skipped: 0, media_dropped: 1 }];
    const results = values.map((value, i) => oks[i]
      ? { cell: `s0${i + 2}`, accounts: [String(i)], ok: true as const, value }
      : { cell: `s0${i + 2}`, accounts: [String(i)], ok: false as const, error: new Error("down") });
    const out = mergeCopies(results);
    expect({ copied: out.copied, skipped: out.skipped, media_dropped: out.media_dropped }).toEqual(total);
    expect(out.cells.map((c) => c.copied)).toEqual(perCell);
  });
});

describe("mergeSplitConfigs", () => {
  it("unions the answered Cells' configs", () => {
    expect(mergeSplitConfigs([
      { cell: "s02", accounts: ["1"], ok: true, value: { configs: { 1: "a" } } },
      { cell: "s03", accounts: ["2"], ok: false, error: null },
      { cell: "s04", accounts: ["3"], ok: true, value: { configs: { 3: "c" } } },
    ])).toEqual({ 1: "a", 3: "c" });
  });
});

describe("creatorList", () => {
  const nameOf = (id: string) => ({ a: "Ann", b: "Bea" } as Record<string, string>)[id];
  it.each([
    [["a", "b"], "s02", "Ann, Bea"],
    [["c"], "s04", "1 Creator on Cell s04"],
    [["a", "c", "d"], "s04", "Ann, 2 Creators on Cell s04"],
    [["c"], null, "1 Creator"],
  ] as const)("%j on %s → %s", (ids, cell, want) => {
    expect(creatorList(ids, nameOf, cell)).toBe(want);
  });


});


it.each([
  [new RelayError(409, { detail: { error: "not_owner" } }), "not_owner", "Request failed (HTTP 409, not_owner)"],
  [new RelayError(409, { detail: { error: "split_inbox_stale_group" } }, "Inbox changed"), "split_inbox_stale_group", "Request failed (HTTP 409, split_inbox_stale_group)"],
  [new RelayError(409, { detail: "some text" }), undefined, "Request failed (HTTP 409)"],
  [new TypeError("fetch failed"), undefined, "Connection failed"],
])("describes %s", (error, key, message) => {
  expect(relayErrorKey(error)).toBe(key);
  expect(cellFailure(error)).toBe(message);
});

it.each([
  [[true, true], "success"], [[true, false], "partial"], [[false, false], "failed"],
] as const)("summarizes Cell outcomes %j", (oks, expected) => {
  const cells = mergeCopies(oks.map((ok, i) => ok
    ? { cell: String(i), accounts: [], ok, value: { copied: 0, skipped: 0, media_dropped: 0 } }
    : { cell: String(i), accounts: [], ok, error: new Error("failed") })).cells;
  expect(copyOutcome(cells)).toBe(expected);
});
