import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import type { Subtotal } from "@/lib/format";
import { readDraft, stashDraft } from "@/lib/pendingDraft";

import { addRecordSales, addTimesheetSales, cellShiftSales, type CellShiftSales, type ShiftSalesShare } from "./shiftCellSales";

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

describe("Cell shares in another currency", () => {
  const eur = (s: ShiftSalesShare, currency: string | null = "EUR"): ShiftSalesShare => ({ ...s, currency });
  it("a mixed USD+EUR shift keeps USD cents and subtotals EUR", () => {
    const recs = [{ clock_event_id: 1, sales: 1, sales_cents: 500, subtotals: [{ currency: "USD", cents: 500 }] }];
    const [r] = addRecordSales(recs, [share(1, 7, "a", 300), eur(share(1, 7, "p", 900, 2))]);
    expect([r.sales_cents, r.sales]).toEqual([800, 4]);
    expect(r.subtotals).toEqual([{ currency: "USD", cents: 800 }, { currency: "EUR", cents: 900 }]);
  });
  it("timesheet earnings stay USD; a mixed-currency Creator (null) adds no money", () => {
    const rows: { key: string; recorded_earnings_cents: number; subtotals?: Subtotal[] }[] = [{ key: "7", recorded_earnings_cents: 100 }];
    const [r] = addTimesheetSales(rows, [eur(share(1, 7, "p", 900)), eur(share(1, 7, "m", 50), null), share(1, 7, "a", 25)], "employee");
    expect(r.recorded_earnings_cents).toBe(125);
    expect(r.subtotals).toEqual([{ currency: "USD", cents: 25 }, { currency: "EUR", cents: 900 }]);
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

const { readCell, scopeToken } = vi.hoisted(() => ({ readCell: vi.fn(), scopeToken: vi.fn() }));
vi.mock("@/lib/cellFlag", () => ({ cellMode: () => true }));
vi.mock("@/lib/cellMap", () => ({
  controlCell: async () => "s01",
  cellScopeToken: scopeToken,
  onCellMap: () => () => {},
  eachCell: (read: (cell: string) => Promise<unknown>) => Promise.all(["s01", "s02", "s03"].map(read)),
  eachCellSettled: async (read: (cell: string) => Promise<unknown>) => Promise.all(
    ["s01", "s02", "s03"].map(async (cell) => {
      try {
        return { cell, ok: true, value: await read(cell) };
      } catch {
        return { cell, ok: false };
      }
    }),
  ),
}));
vi.mock("@/lib/relay", () => ({ relay: { post: (_path: string, _body: unknown, opts: {cellId: string}) => readCell(opts.cellId) } }));

it.each([
  ["cold body", "cold", 600],
  ["same scope", "owner-a", 650],
  ["different scope", "owner-b", 600],
])("uses last-good shares from previous RQ data only for the same body and viewer (%s)", async (_case, scope, cents) => {
  const events = [{ clock_event_id: 1, employee_id: 7, account_id: null, in_utc: "2026-01-02T09:00:00Z", out_utc: null }];
  readCell.mockImplementation((cell) => Promise.resolve({ shares: cell === "s03" ? [share(1, 7, "b", 50)] : [] }));
  scopeToken.mockReturnValue("owner-a");
  const prev = await cellShiftSales(events);
  scopeToken.mockReturnValue(scope === "cold" ? "owner-a" : scope);
  readCell.mockImplementation((cell) => cell === "s03"
    ? Promise.reject(new Error("down"))
    : Promise.resolve({ shares: [share(1, 7, "a", 100)] }));
  const result = await cellShiftSales(scope === "cold" ? [{ ...events[0], in_utc: "2026-01-03T09:00:00Z" }] : events, undefined, prev);
  expect(result.failedCells).toEqual(["s03"]);
  const rows = addRecordSales([{ clock_event_id: 1, sales: 2, sales_cents: 500 }], result.shares);
  expect(rows[0].sales_cents).toBe(cents);
});

it("an identity switch (qc.clear()) drops last-good shares with no module Map", async () => {
  const qc = new QueryClient();
  const key = ["shifts", "records", "p"] as const;
  const events = [{ clock_event_id: 1, employee_id: 7, account_id: null, in_utc: "2026-01-04T09:00:00Z", out_utc: null }];
  scopeToken.mockReturnValue("owner-a");
  readCell.mockImplementation((cell) => Promise.resolve({ shares: cell === "s03" ? [share(1, 7, "b", 50)] : [] }));
  qc.setQueryData(key, { cellSales: await cellShiftSales(events) });
  qc.clear();
  readCell.mockImplementation((cell) => cell === "s03" ? Promise.reject(new Error("down")) : Promise.resolve({ shares: [] }));
  const next = await cellShiftSales(events, undefined, qc.getQueryData<{ cellSales: CellShiftSales }>(key)?.cellSales);
  expect({ shares: next.shares, failedCells: next.failedCells }).toEqual({ shares: [], failedCells: ["s03"] });
});

it("keys last-good shares by the scope read before the Cells answer", async () => {
  const events = [{ clock_event_id: 1, employee_id: 7, account_id: null, in_utc: "2026-01-05T09:00:00Z", out_utc: null }];
  scopeToken.mockReturnValue("owner-a");
  readCell.mockImplementation((cell) => {
    scopeToken.mockReturnValue("owner-b");
    return Promise.resolve({ shares: cell === "s03" ? [share(1, 7, "b", 50)] : [] });
  });
  const prev = await cellShiftSales(events);
  scopeToken.mockReturnValue("owner-b");
  readCell.mockImplementation((cell) => cell === "s03" ? Promise.reject(new Error("down")) : Promise.resolve({ shares: [] }));
  expect((await cellShiftSales(events, undefined, prev)).shares).toEqual([]);
});

it("simulated reload recovers fresh cell shares on a new QueryClient while preserving a never-lose pendingDraft", async () => {
  const draftKey = "chatterly:nudge-draft:shift-reload";
  stashDraft(draftKey, { draft: { msg: "unsent edit" }, base: { msg: "" }, at: 1 });
  const events = [{ clock_event_id: 1, employee_id: 7, account_id: null, in_utc: "2026-01-06T09:00:00Z", out_utc: null }];
  scopeToken.mockReturnValue("owner-a");
  readCell.mockImplementation((cell) => Promise.resolve({ shares: cell === "s03" ? [share(1, 7, "b", 75)] : [] }));
  const reloaded = new QueryClient();
  const fresh = await cellShiftSales(events, undefined, reloaded.getQueryData<{ cellSales: CellShiftSales }>(["shifts", "records", "p"])?.cellSales);
  expect(fresh.shares).toEqual([share(1, 7, "b", 75)]);
  expect(fresh.failedCells).toEqual([]);
  expect(readDraft<{ msg: string }>(draftKey)?.draft).toEqual({ msg: "unsent edit" });
  localStorage.clear();
  reloaded.clear();
});
