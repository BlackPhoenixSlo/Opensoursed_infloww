import { describe, expect, it } from "vitest";

import type { CellMap } from "./cellInbox";
import { reassignResult, mergeCellAnswers, windowPosts, type CellAnswer, type SalesWindow } from "./clockReassign";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "a1", cell: "s02" }, { platform: "onlyfans", account_id: "a2", cell: "s03" }],
};
const span = (account_id: string, from = "f", to = "t") => ({ account_id, from, to });

describe("windowPosts", () => {
  it.each<[string, SalesWindow, string[]]>([
    ["one post per Creator, sorted by Cell", { clock_event_id: 1, employee_id: 5, clock: [], spans: [span("a2"), span("a1"), span("a2", "g")] },
      ["s02:a1:1", "s03:a2:2"]],
    ["no Employee: nothing to move", { clock_event_id: 1, employee_id: null, clock: [], spans: [span("a1")] }, []],
    ["a Creator outside the map is skipped", { clock_event_id: 1, employee_id: 5, clock: [], spans: [span("zz")] }, []],
  ])("%s", (_n, w, want) => {
    expect(windowPosts(w, MAP).map((p) => `${p.cell}:${p.accountId}:${p.spans.length}`)).toEqual(want);
  });
});

describe("mergeCellAnswers + reassignResult", () => {
  const ans = (updated: number): PromiseSettledResult<CellAnswer> =>
    ({ status: "fulfilled", value: { updated, tx_ids: Array.from({ length: updated }, (_, i) => i), skipped_split: 1, attributed_employee_id: 9 } });
  const posts = windowPosts({ clock_event_id: 1, employee_id: 5, clock: [], spans: [span("a1"), span("a2")] }, MAP);

  it("sums every Cell", () => {
    const r = mergeCellAnswers(posts, [ans(2), ans(3)]);
    expect(r).toMatchObject({ updated: 5, skipped_split: 2, attributed_employee_id: 9 });
    expect(reassignResult(r.skipped_split, r.cells).note).toContain("a1 (s02) 2, a2 (s03) 3");
  });

  it("a failed Cell is named and its sales are not counted", () => {
    const r = mergeCellAnswers(posts, [ans(2), { status: "rejected", reason: new Error("502") }]);
    expect(r.updated).toBe(2);
    expect(reassignResult(r.skipped_split, r.cells)).toMatchObject({ error: "a2 (s03) — Move unconfirmed." });
  });

  it("nothing to send: no note", () => {
    expect(reassignResult(0, mergeCellAnswers([], []).cells)).toEqual({ note: null, error: null });
  });
});
