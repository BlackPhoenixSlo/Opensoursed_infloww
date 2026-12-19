import { afterEach, describe, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { controlCell, forgetCellMap, loadCellMap, refreshCellMap } from "./cellMap";
import type { CellMap } from "./cellInbox";
import { acrossCells, acrossCellsPartial, failedCellsOfPages, mergePerEmployee, mergePerModel, mergeReferrals, oneOrAcrossCellsPartial } from "./cellStats";
import { mergeReportRevenue, type ReportRevResp, type ReportRevRow } from "@/lib/cellReads";
import { relay, RelayError } from "./relay";
import type { PerEmployeeRow, PerModelRow } from "@/hooks/useStats";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [
    { platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "onlyfans", account_id: "11", cell: "s02" },
    { platform: "fansly", account_id: "10", cell: "s03" },
  ],
};

function cellsOn(on: boolean) {
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  if (on) {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
  }
  resetCellFlagForTests();
}

afterEach(() => { cellsOn(false); forgetCellMap(); vi.restoreAllMocks(); });

const kind = (k: string, total: number, net: number, count = 1, missing = 0): ReportRevRow =>
  ({ day: null, kind: k, total_cents: total, count, net_cents: net, net_missing_count: missing, fee_cents: total - net, vat_cents: 0 });

describe("mergeReportRevenue", () => {
  it.each([
    ["no Cells", [], []],
    ["one Cell is identity", [[kind("tip", 500, 400)]], [kind("tip", 500, 400)]],
    ["same kind sums every figure", [[kind("tip", 500, 400, 2, 1)], [kind("tip", 300, 240, 1, 0)]],
      [kind("tip", 800, 640, 3, 1)]],
    ["disjoint kinds keep the service order (-total, kind)", [[kind("tip", 100, 80)], [kind("ppv_message", 900, 720), kind("custom", 100, 80)]],
      [kind("ppv_message", 900, 720), kind("custom", 100, 80), kind("tip", 100, 80)]],
  ])("%s", (_name, parts, rows) => {
    expect(mergeReportRevenue(parts.map((r) => ({ rows: r }))).rows).toEqual(rows);
  });

  it("total of the merge equals the sum of the per-Cell totals", () => {
    const a = [kind("subscription", 1234, 987), kind("tip", 50, 40)];
    const b = [kind("tip", 75, 60), kind("ppv_post", 999, 799)];
    const sum = (rs: ReportRevRow[]) => rs.reduce((n, r) => n + r.total_cents, 0);
    expect(sum(mergeReportRevenue([{ rows: a }, { rows: b }]).rows)).toBe(sum(a) + sum(b));
  });

  it("history gaps concatenate; absent stays absent", () => {
    expect(mergeReportRevenue([{ rows: [], history_missing_days: 1 }, { rows: [], history_missing_days: 2 }]).history_missing_days)
      .toBe(3);
    expect(mergeReportRevenue([{ rows: [] }])).not.toHaveProperty("history_missing_days");
  });

  it("a Creator's own currency survives the merge; empty Cells don't vote; disagreeing Cells say null", () => {
    expect(mergeReportRevenue([{ rows: [kind("tip", 261, 209)], currency: "EUR" }, { rows: [], currency: "USD" }]).currency).toBe("EUR");
    expect(mergeReportRevenue([{ rows: [], currency: "EUR" }, { rows: [], currency: "CLP" }]).currency).toBeNull();
    expect(mergeReportRevenue([{ rows: [] }])).not.toHaveProperty("currency");
  });

  const usd = (cents: number, net_cents = 0) => ({ currency: "USD", cents, net_cents });
  const eur = (cents: number, net_cents = 0) => ({ currency: "EUR", cents, net_cents });
  it.each([
    ["Cells disagree: rows keep the USD Cell's, the EUR Cell's money is a subtotal",
      [{ rows: [kind("tip", 100, 80)], currency: "USD", subtotals: [usd(100, 80)] },
        { rows: [kind("tip", 261, 209)], currency: "EUR", subtotals: [usd(0), eur(261, 209)] }],
      { rows: [kind("tip", 100, 80)], currency: null, subtotals: [usd(100, 80), eur(261, 209)] }],
    ["only the EUR Cell holds money: rows and currency are EUR",
      [{ rows: [], currency: "USD", subtotals: [usd(0)] },
        { rows: [kind("tip", 261, 209)], currency: "EUR", subtotals: [usd(0), eur(261, 209)] }],
      { rows: [kind("tip", 261, 209)], currency: "EUR", subtotals: [usd(0), eur(261, 209)] }],
    ["two non-USD Cells disagree: no rows, both subtotals",
      [{ rows: [kind("tip", 261, 209)], currency: "EUR", subtotals: [eur(261, 209)] },
        { rows: [kind("tip", 5000, 4000)], currency: "CLP", subtotals: [{ currency: "CLP", cents: 5000, net_cents: 4000 }] }],
      { rows: [], currency: null, subtotals: [{ currency: "CLP", cents: 5000, net_cents: 4000 }, eur(261, 209)] }],
  ])("%s", (_name, parts, want) => {
    expect(mergeReportRevenue(parts)).toEqual(want);
  });

  it("subtotals sum per currency, gross and net, never across currencies; absent stays absent", () => {
    const sub = (currency: string, cents: number, net_cents: number) => ({ currency, cents, net_cents });
    expect(mergeReportRevenue([
      { rows: [], subtotals: [sub("USD", 100, 80), sub("EUR", 261, 209)] },
      { rows: [], subtotals: [sub("USD", 50, 40), sub("CLP", 1234, 987)] },
    ]).subtotals).toEqual([sub("USD", 150, 120), sub("CLP", 1234, 987), sub("EUR", 261, 209)]);
    expect(mergeReportRevenue([{ rows: [] }])).not.toHaveProperty("subtotals");
  });
});

describe("mergeReferrals", () => {
  it("rows and unavailable concatenate across Cells", () => {
    const r = (id: string, c: number) => ({ account_id: id, total_cents: c, by_day: [] });
    expect(mergeReferrals([{ rows: [r("10", 5)], unavailable: ["11"] }, { rows: [r("20", 7)], unavailable: [] }]))
      .toEqual({ rows: [r("10", 5), r("20", 7)], unavailable: ["11"] });
  });
});

describe("mergePerEmployee", () => {
  const emp = (id: number | null, rev: number, msgs: number, ppv = 0, tip = 0): PerEmployeeRow => ({
    employee_id: id, display_name: id === null ? "Unattributed" : `E${id}`, messages_sent: msgs, ppv_conversions: ppv ? 1 : 0,
    revenue_cents: rev, revenue_by_kind: { ppv, tip },
  });
  const day = (start: string, rev: number, msg: number, tip: number) => ({ start, revenue_cents: rev, messages_cents: msg, tips_cents: tip });

  it.each([
    ["no Cells: empty, with an empty series", [], { employees: [], attribution_fallback: null, series: [] }],
    ["same employee and Unattributed sum; series sums per day",
      [
        { employees: [emp(1, 500, 3, 400, 100), emp(null, 50, 0, 0, 50)], attribution_fallback: null,
          series: [day("2026-11-01", 300, 300, 0), day("2026-11-02", 250, 100, 150)] },
        { employees: [emp(1, 200, 2, 200, 0), emp(2, 900, 1, 900, 0)], attribution_fallback: "fb",
          series: [day("2026-11-01", 1100, 1100, 0), day("2026-11-02", 0, 0, 0)] },
      ],
      { employees: [emp(2, 900, 1, 900, 0), { ...emp(1, 700, 5, 600, 100), ppv_conversions: 2 }, emp(null, 50, 0, 0, 50)],
        attribution_fallback: "fb", series: [day("2026-11-01", 1400, 1400, 0), day("2026-11-02", 250, 100, 150)] }],
  ])("%s", (_name, parts, want) => {
    expect(mergePerEmployee(parts)).toEqual(want);
  });

  it("row and report subtotals sum per currency", () => {
    const usd = (c: number) => ({ currency: "USD", cents: c });
    const eur = (c: number) => ({ currency: "EUR", cents: c });
    const out = mergePerEmployee([
      { employees: [{ ...emp(1, 5, 1, 5), subtotals: [usd(5), eur(261)] }], attribution_fallback: null, subtotals: [usd(5), eur(341)] },
      { employees: [{ ...emp(1, 7, 1, 7), subtotals: [usd(7)] }], attribution_fallback: null, subtotals: [usd(7)] },
    ]);
    expect(out.employees[0].subtotals).toEqual([usd(12), eur(261)]);
    expect(out.subtotals).toEqual([usd(12), eur(341)]);
  });

  it("does not mutate the Cell answers", () => {
    const a = { employees: [emp(1, 5, 1, 5)], attribution_fallback: null };
    mergePerEmployee([a, { employees: [emp(1, 5, 1, 5)], attribution_fallback: null }]);
    expect(a.employees[0]).toEqual(emp(1, 5, 1, 5));
  });
});

describe("mergePerModel", () => {
  const model = (id: string, total: number) => ({ account_id: id, total_revenue_cents: total }) as PerModelRow;
  it.each([
    ["rows concat, sorted by total", ["unavailable", "unavailable"], "unavailable"],
    ["expires_at wins over transactions", ["transactions_31d", "subscription_expires_at"], "subscription_expires_at"],
    ["transactions over unavailable", ["unavailable", "transactions_31d"], "transactions_31d"],
  ])("%s", (_name, sources, want) => {
    const got = mergePerModel([
      { from: "2026-11-01", to: "2026-11-30", active_subs_source: sources[0], per_model: [model("10", 5)] },
      { from: "2026-11-01", to: "2026-11-30", active_subs_source: sources[1], per_model: [model("20", 9)] },
    ]);
    expect(got).toEqual({ from: "2026-11-01", to: "2026-11-30", active_subs_source: want, per_model: [model("20", 9), model("10", 5)] });
  });

  it("USD rows first, then each currency, a mixed ledger last; by total within a currency", () => {
    const priced = (id: string, total: number, currency: string | null) => ({ ...model(id, total), currency });
    const cell = (rows: PerModelRow[]) => ({ from: null, to: null, active_subs_source: "unavailable", per_model: rows });
    const got = mergePerModel([cell([priced("e1", 90_000, "EUR"), priced("u1", 5, "USD")]),
      cell([priced("m", 99_999, null), priced("b", 70_000, "BRL"), priced("u2", 9, "USD"), priced("e2", 100, "EUR")])]);
    expect(got.per_model.map((r) => r.account_id)).toEqual(["u2", "u1", "b", "e1", "e2", "m"]);
  });
});

describe("acrossCells", () => {
  it("env unset: one plain read, no Cell map asked", async () => {
    const get = vi.spyOn(relay, "get").mockResolvedValue({ rows: [kind("tip", 5, 4)] });
    expect(await acrossCells<ReportRevResp>("/admin/stats/revenue?group_by=kind", mergeReportRevenue)).toEqual({ rows: [kind("tip", 5, 4)] });
    expect(get.mock.calls).toEqual([["/admin/stats/revenue?group_by=kind", undefined]]);
  });

  it("Cell mode: one read per data Cell holding the actor's Creators, merged", async () => {
    cellsOn(true);
    const get = vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      return Promise.resolve({ rows: [kind("tip", ctx?.cellId === "s02" ? 300 : 200, 0)] });
    }) as typeof relay.get);
    const got = await acrossCells<ReportRevResp>("/admin/stats/revenue?group_by=kind", mergeReportRevenue, { priority: "background" });
    expect(got.rows).toEqual([kind("tip", 500, 0, 2)]);
    expect(get.mock.calls.filter(([p]) => p !== "/auth/cells").map(([, ctx]) => ctx))
      .toEqual([{ priority: "background", cellId: "s02" }, { priority: "background", cellId: "s03" }]);
  });

  it("uses a recent map immediately and refreshes it after the interval", async () => {
    cellsOn(true);
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    const moved = { ...MAP, placement_gen: 2, cells: ["s02", "s04"],
      accounts: MAP.accounts.map((a) => a.cell === "s03" ? { ...a, cell: "s04" } : a) };
    const get = vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(moved);
      const total = ctx?.cellId === "s04" ? 500 : ctx?.cellId === "s02" ? 300 : 200;
      return Promise.resolve({ rows: [kind("tip", total, 0)] });
    }) as typeof relay.get);
    get.mockResolvedValueOnce(MAP);
    await loadCellMap();
    expect((await acrossCells<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue)).rows).toEqual([kind("tip", 500, 0, 2)]);
    expect(get.mock.calls.filter(([path]) => path === "/auth/cells")).toHaveLength(1);
    now.mockReturnValue(11_000);
    expect((await acrossCells<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue)).rows).toEqual([kind("tip", 800, 0, 2)]);
    expect(get.mock.calls.filter(([path]) => path === "/auth/cells")).toHaveLength(2);
  });

  it("rejects totals when the placement changes during fan-out", async () => {
    cellsOn(true);
    const get = vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return { ...MAP, placement_gen: 2 };
      if (ctx?.cellId === "s03") await refreshCellMap(true);
      return { rows: [] };
    }) as typeof relay.get);
    get.mockResolvedValueOnce(MAP);
    await expect(acrossCells<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue)).rejects.toThrow("Cell map changed");
  });

  it("Cell mode: a Cell that fails fails the read (no silent partial total)", async () => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      return ctx?.cellId === "s03" ? Promise.reject(new Error("down")) : Promise.resolve({ rows: [] });
    }) as typeof relay.get);
    await expect(acrossCells<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue)).rejects.toThrow("down");
  });
});

describe("acrossCellsPartial", () => {
  it("Cell mode: one reloading Cell (502) returns surviving Cell's rows + failedCells", async () => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      if (ctx?.cellId === "s03") return Promise.reject(new RelayError(502, "bad gateway"));
      return Promise.resolve({ rows: [kind("tip", 300, 240)] });
    }) as typeof relay.get);
    const got = await acrossCellsPartial<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue);
    expect(got.rows).toEqual([kind("tip", 300, 240)]);
    expect(got.failedCells).toEqual(["s03"]);
  });

  it("Cell mode: one hanging Cell times out and returns surviving Cell's rows + failedCells", async () => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      if (ctx?.cellId === "s03") return new Promise(() => {});
      return Promise.resolve({ rows: [kind("tip", 300, 240)] });
    }) as typeof relay.get);
    const got = await oneOrAcrossCellsPartial<ReportRevResp>("/admin/stats/revenue", null, mergeReportRevenue, { timeoutMs: 25 });
    expect(got.rows).toEqual([kind("tip", 300, 240)]);
    expect(got.failedCells).toEqual(["s03"]);
  });

  it("Cell mode: throws when every Cell fails", async () => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      return Promise.reject(new RelayError(503, "unavailable"));
    }) as typeof relay.get);
    await expect(acrossCellsPartial<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue)).rejects.toThrow(RelayError);
  });

  it.each([401, 403, 409])("Cell mode: re-throws %i refusal instead of degrading to failedCells", async (status) => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      if (ctx?.cellId === "s03") return Promise.reject(new RelayError(status, { error: "refused" }));
      return Promise.resolve({ rows: [kind("tip", 300, 240)] });
    }) as typeof relay.get);
    await expect(acrossCellsPartial<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue)).rejects.toMatchObject({ status });
  });

  it("oneOrAcrossCellsPartial respects timeoutMs on single-account reads", async () => {
    vi.spyOn(relay, "get").mockImplementation((() => new Promise(() => {})) as typeof relay.get);
    await expect(oneOrAcrossCellsPartial<ReportRevResp>("/admin/stats/revenue", "10", mergeReportRevenue, { timeoutMs: 20 }))
      .rejects.toMatchObject({ name: "TimeoutError" });
  });

  it("failedCellsOfPages deduplicates failedCells across pages", () => {
    expect(failedCellsOfPages(undefined)).toEqual([]);
    expect(failedCellsOfPages([{ failedCells: ["s03", "s02"] }, {}, { failedCells: ["s03", "s04"] }]))
      .toEqual(["s03", "s02", "s04"]);
  });
});

describe("controlCell", () => {
  it("env unset: undefined, no Cell map asked", async () => {
    const get = vi.spyOn(relay, "get");
    expect(await controlCell()).toBeNull();
    expect(get).not.toHaveBeenCalled();
  });
  it("Cell mode: the map's Control Cell", async () => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockResolvedValue(MAP);
    expect(await controlCell()).toBe("s01");
  });
});
