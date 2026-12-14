import { describe, expect, it } from "vitest";

import { bulkAddReducer, bulkView, INITIAL_BULK, type BulkAction } from "./bulkAddForm";

const csv = "Jess,jess.t,welcome1\nBad,x,y";
const run = (a: BulkAction[]) => a.reduce(bulkAddReducer, INITIAL_BULK);

describe("bulk add form", () => {
  it.each<[string, BulkAction[], ReturnType<typeof bulkView>]>([
    ["empty", [], { canCheck: false, good: 0, canAdd: false, done: false, added: 0 }],
    ["typed", [{ type: "text", value: csv }], { canCheck: true, good: 0, canAdd: false, done: false, added: 0 }],
    ["checked", [{ type: "text", value: csv }, { type: "check" }], { canCheck: true, good: 1, canAdd: true, done: false, added: 0 }],
    ["file reads and checks at once", [{ type: "file", text: csv }], { canCheck: true, good: 1, canAdd: true, done: false, added: 0 }],
    ["busy blocks add", [{ type: "file", text: csv }, { type: "start" }], { canCheck: true, good: 1, canAdd: false, done: false, added: 0 }],
    ["row results", [{ type: "file", text: csv }, { type: "start" }, { type: "result", line: 1, value: "added" }, { type: "finish" }],
      { canCheck: true, good: 1, canAdd: true, done: true, added: 1 }],
  ])("%s", (_n, a, want) => expect(bulkView(run(a))).toEqual(want));

  it("edit returns to the text", () => {
    const f = run([{ type: "file", text: csv }, { type: "edit" }]);
    expect([f.rows, f.text]).toEqual([null, csv]);
  });
});
