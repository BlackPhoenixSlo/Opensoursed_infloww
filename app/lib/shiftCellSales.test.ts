import { describe, expect, it } from "vitest";

import { addRecordSales, addTimesheetSales, type ShiftSalesShare } from "./shiftCellSales";

const share = (clock_event_id: number, employee_id: number, account_id: string, cents: number, sales = 1): ShiftSalesShare =>
  ({ clock_event_id, employee_id, account_id, cents, sales });

describe("addRecordSales", () => {
  const recs = [
    { clock_event_id: 1, sales: 2, sales_cents: 500 },
    { clock_event_id: 2, sales: 0, sales_cents: 0 },
  ];
  it.each([
    ["no shares keeps rows", [], [500, 0], [2, 0]],
    ["adds to Control figures", [share(1, 7, "a", 300, 1)], [800, 0], [3, 0]],
    ["sums two Cells on one event", [share(2, 7, "a", 100, 1), share(2, 7, "b", 50, 2)], [500, 150], [2, 3]],
    ["ignores unknown event", [share(9, 7, "a", 999)], [500, 0], [2, 0]],
  ])("%s", (_n, shares, cents, sales) => {
    const out = addRecordSales(recs, shares);
    expect(out.map((r) => r.sales_cents)).toEqual(cents);
    expect(out.map((r) => r.sales)).toEqual(sales);
  });
});

describe("addTimesheetSales", () => {
  const rows = [
    { key: "7", recorded_earnings_cents: 100 },
    { key: "a", recorded_earnings_cents: 0 },
  ];
  it.each([
    ["employee group keys by employee", "employee", [share(1, 7, "a", 250), share(2, 7, "b", 50)], [400, 0]],
    ["account group keys by Creator", "account", [share(1, 7, "a", 250), share(2, 8, "a", 50)], [100, 300]],
    ["unknown key ignored", "employee", [share(1, 99, "a", 250)], [100, 0]],
    ["no shares", "account", [], [100, 0]],
  ] as const)("%s", (_n, group, shares, cents) => {
    expect(addTimesheetSales(rows, [...shares], group).map((r) => r.recorded_earnings_cents)).toEqual(cents);
  });
});
