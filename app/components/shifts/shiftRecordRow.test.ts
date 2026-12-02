import { expect, it } from "vitest";
import { canReassignSales, INITIAL_RECORD, recordReducer } from "./shiftRecordRow";

it.each([[0, false, false], [0, true, true], [2, false, true]])(
  "can reassign %s sales in Cells = %s", (sales, inCells, expected) => {
    expect(canReassignSales(sales, inCells)).toBe(expected);
  },
);

it("one result closes the form and keeps both split and failed Creator details", () => {
  const cells = [{ cell: "s02", accountId: "a1", ok: false as const, reason: "Forbidden" }];
  const state = recordReducer({ ...INITIAL_RECORD, mode: "reassign" }, { type: "reassigned", skipped: 1, cells });
  expect(state).toMatchObject({ mode: null, error: "a1 (s02) — Forbidden." });
  expect(state.note).toContain("1 split sale");
});
