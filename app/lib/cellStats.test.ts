import { readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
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

  const oneCellFails = (error: unknown) => vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return Promise.resolve(MAP);
    if (ctx?.cellId === "s03") return Promise.reject(error);
    return Promise.resolve({ rows: [kind("tip", 300, 240)] });
  }) as typeof relay.get);

  it.each([
    ["500 with a JSON body", new RelayError(500, { detail: "boom" })],
    ["502 relaying an upstream status", new RelayError(502, { detail: { upstream_status: 500 } })],
    ["503 with a JSON body", new RelayError(503, { detail: "draining" })],
  ])("Cell mode: one Cell answering %s degrades to failedCells", async (_name, error) => {
    cellsOn(true);
    oneCellFails(error);
    const got = await acrossCellsPartial<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue);
    expect(got.rows).toEqual([kind("tip", 300, 240)]);
    expect(got.failedCells).toEqual(["s03"]);
  });

  it("Cell mode: faultThrows re-throws a 500 Cell but still degrades a down one", async () => {
    cellsOn(true);
    oneCellFails(new RelayError(500, { detail: "boom" }));
    await expect(acrossCellsPartial<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue, { faultThrows: true }))
      .rejects.toMatchObject({ status: 500 });
    vi.restoreAllMocks();
    forgetCellMap();
    oneCellFails(new RelayError(503, "unavailable"));
    const got = await acrossCellsPartial<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue, { faultThrows: true });
    expect(got.failedCells).toEqual(["s03"]);
  });

  it("Cell mode: every Cell answering 500 still throws", async () => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      return Promise.reject(new RelayError(500, { detail: "boom" }));
    }) as typeof relay.get);
    await expect(acrossCellsPartial<ReportRevResp>("/admin/stats/revenue", mergeReportRevenue)).rejects.toMatchObject({ status: 500 });
  });

  it.each([401, 403, 404, 409])("Cell mode: re-throws %i refusal instead of degrading to failedCells", async (status) => {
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

type Label = [labelFile: string, reads: string | string[]];
type Consumer = { via?: string[]; shown: Record<string, Label>; rendered?: string; faultThrows?: true };
const self = (file: string, reads: string | string[], rendered?: string): Consumer =>
  ({ shown: { [file]: [file, reads] }, ...(rendered ? { rendered } : {}) });
const via = (hooks: string[], shown: Record<string, Label>): Consumer => ({ via: hooks, shown });
const MARKER = "components/assistant/MarkerCards.tsx";
const CHARTS = "components/stats/EmployeeReportCharts.tsx";
const COMPETITOR = "components/home/CompetitorReports.tsx";
const DASHBOARD = "components/home/DashboardHeader.tsx";
const KPI = "components/stats/PerModelKpiGrid.tsx";
const INGEST = "components/stats/IngestHealthBanner.tsx";
const BANNER = "components/setup/MirrorFreshnessBanner.tsx";
const EXPORT = "components/stats/employeeExport.ts";
const DASHBOARD_TEST = "components/home/DashboardHeader.cells.test.tsx";

const CONSUMERS: Record<string, Consumer[]> = {
  [MARKER]: [0, 1, 2, 3].map(() => self(MARKER, "q.data?.failedCells")),
  "components/settings/MessagingSettingsTab.tsx": [self("components/settings/MessagingSettingsTab.tsx", "muteStatus.failedCells")],
  [DASHBOARD]: [
    self(DASHBOARD, "sales.data?.failedCells", DASHBOARD_TEST),
    self(DASHBOARD, ["revenue.data?.failedCells", "reversed.data?.failedCells"], DASHBOARD_TEST),
  ],
  [COMPETITOR]: [self(COMPETITOR, "q.data?.failedCells", "components/home/CompetitorReports.cells.test.tsx")],
  "components/messages/CustomsTab.tsx": [self("components/messages/CustomsTab.tsx", "failedCells")],
  [BANNER]: [{ shown: {}, faultThrows: true, rendered: "components/setup/MirrorFreshnessBanner.test.tsx" }],
  [EXPORT]: [0, 1].map(() => self(EXPORT, "data.failedCells")),
  "hooks/useStats.ts": [
    via(["useAttributionCoverage"], { "components/stats/CoverageHeader.tsx": ["components/stats/CoverageHeader.tsx", "q.data?.failedCells"] }),
    via(["usePerEmployee"], { "components/stats/PerEmployeeTable.tsx": ["components/stats/PerEmployeeTable.tsx", "q.data?.failedCells"] }),
    via(["useChattingStats"], {
      "components/stats/ChattingStatsTable.tsx": ["components/stats/ChattingStatsTable.tsx", "q.data?.failedCells"],
      [CHARTS]: [CHARTS, "stats.data?.failedCells"],
      "components/stats/EmployeeReport.tsx": [CHARTS, "stats.data?.failedCells"],
    }),
    via(["useChattingSeries"], { [CHARTS]: [CHARTS, "series.data?.failedCells"] }),
    via(["fetchPerModelCardsRefresh"], { [KPI]: [KPI, "data?.failedCells"] }),
    via(["usePerModel"], { [COMPETITOR]: [COMPETITOR, "perModel.data?.failedCells"], [KPI]: [KPI, "data?.failedCells"] }),
    via(["useUnattributedRecent"], {
      "components/stats/UnattributedDrawer.tsx": ["components/stats/UnattributedDrawer.tsx", "q.data?.failedCells"],
    }),
    via(["useIngestHealth"], { [INGEST]: [INGEST, "q.data?.failedCells"], "components/stats/EmployeeReport.tsx": [INGEST, "q.data?.failedCells"] }),
    via(["useSalesNeedingAttribution"], {
      "components/stats/SalesNeedingAttributionCard.tsx": ["components/stats/SalesNeedingAttributionCard.tsx", "q.data?.failedCells"],
    }),
  ],
  "hooks/useAutoFollowList.ts": [via(["useAutoFollowStats"], {
    "components/growth/AutoFollowList.tsx": ["components/growth/AutoFollowList.tsx", "stats.data?.failedCells"],
  })],
  "hooks/useTopTippers.ts": [via(["useTopTippers"], {
    "components/messages/TopTippersCard.tsx": ["components/messages/TopTippersCard.tsx", "q.data?.failedCells"],
  })],
  "hooks/useReferrals.ts": [via(["useReferrals", "useReferralRevenue"], {
    [DASHBOARD]: [DASHBOARD, "referrals.data?.failedCells"],
    [COMPETITOR]: [COMPETITOR, ["refs.data?.failedCells", "refsPrior.data?.failedCells"]],
  })],
  "hooks/useSavedReplies.ts": [via(["useScriptsOverview"], {
    "components/growth/ScriptsPage.tsx": ["components/growth/ScriptsPage.tsx", "overviewQ.data?.failedCells"],
    "components/growth/AllModelsView.tsx": ["components/growth/AllModelsView.tsx", "data?.failedCells"],
  })],
};

describe("acrossCellsPartial consumers: each read's own failedCells reaches a partial label or a throw", () => {
  const ROOT = resolve(__dirname, "..");
  const sources = (dir: string): string[] => readdirSync(join(ROOT, dir), { withFileTypes: true }).flatMap((e) => {
    const rel = dir ? `${dir}/${e.name}` : e.name;
    if (e.isDirectory()) return ["node_modules", ".next", "test-support"].includes(e.name) ? [] : sources(rel);
    return /\.tsx?$/.test(e.name) && !/\.test\.tsx?$|^test-utils\.tsx$/.test(e.name) ? [rel] : [];
  });
  const files = sources("").filter((f) => f !== "lib/cellStats.ts");
  const text = new Map(files.map((f) => [f, readFileSync(join(ROOT, f), "utf8")]));
  const callArgs = (src: string, at: number) => {
    const open = src.indexOf("(", at);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
      depth += src[i] === "(" ? 1 : src[i] === ")" ? -1 : 0;
      if (!depth) return src.slice(open, i + 1);
    }
    return src.slice(open);
  };
  const calls = new Map(files.flatMap((f) => {
    const found = [...text.get(f)!.matchAll(/\b(?:acrossCellsPartial|oneOrAcrossCellsPartial)\s*[<(]/g)];
    return found.length ? [[f, found.map((m) => callArgs(text.get(f)!, m.index!))] as const] : [];
  }));
  const callers = (hook: string, home: string) =>
    files.filter((f) => f !== home && new RegExp(`(?<!function )\\b${hook}\\(`).test(text.get(f)!));
  const topLevel = (src: string) => {
    const heads = [...src.matchAll(/^(?:export )?(?:default )?(?:async )?(?:function\s+|const\s+)(\w+)/gm)];
    return heads.map((m, i) => [m[1], src.slice(m.index!, heads[i + 1]?.index ?? src.length)] as const);
  };

  it("a same-file wrapper of a listed hook is listed in via", () => {
    const missing = Object.entries(CONSUMERS).flatMap(([file, cs]) => {
      const hooks = new Set(cs.flatMap((c) => c.via ?? []));
      return topLevel(text.get(file)!).filter(([name, body]) =>
        !hooks.has(name) && [...hooks].some((h) => new RegExp(`\\b${h}\\(`).test(body))).map(([name]) => `${file}:${name}`);
    });
    expect(missing).toEqual([]);
  });

  it("the table lists every call site", () => {
    expect(Object.fromEntries([...calls].map(([f, cs]) => [f, cs.length])))
      .toEqual(Object.fromEntries(Object.entries(CONSUMERS).map(([f, cs]) => [f, cs.length])));
  });

  const labels = (src: string) => [
    ...[...src.matchAll(/<PartialCells\b/g)].map((m) => src.slice(m.index!, src.indexOf("/>", m.index!))),
    ...[...src.matchAll(/\bpartialCellsLabel\(/g)].map((m) => callArgs(src, m.index!)),
    ...[...src.matchAll(/\{ title: "[^"]*", failedCells: (.*?), rows: /g)].map((m) => m[1]),
  ];
  const declOf = (src: string, name: string) => {
    const at = src.search(new RegExp(`\\bconst ${name}\\s*=`));
    return at < 0 ? "" : src.slice(at, src.indexOf(";\n", at));
  };
  const reaches = (src: string, read: string) => labels(src).some((expr) =>
    expr.includes(read) || [...new Set(expr.match(/\b[A-Za-z_]\w*\b/g) ?? [])].some((id) => declOf(src, id).includes(read)));

  it("the binding check fails once one label is removed", () => {
    const src = text.get(DASHBOARD)!;
    const cut = src.replace(/<PartialCells cells=\{sales\.data\?\.failedCells\}[^>]*\/>/, "");
    expect(cut).not.toBe(src);
    expect(reaches(src, "sales.data?.failedCells")).toBe(true);
    expect(reaches(cut, "sales.data?.failedCells")).toBe(false);
    expect(reaches(cut, "revenue.data?.failedCells")).toBe(true);
    const exp = text.get(EXPORT)!;
    const bare = exp.replace(/failedCells: missing\(data\.failedCells\), /g, "");
    expect(bare).not.toBe(exp);
    expect(reaches(exp, "data.failedCells")).toBe(true);
    expect(reaches(bare, "data.failedCells")).toBe(false);
  });

  it("reportExport writes a Section's failedCells as a partial label", () => {
    expect(reaches(text.get("lib/reportExport.ts")!, "s.failedCells")).toBe(true);
  });

  const rows = Object.entries(CONSUMERS).flatMap(([file, cs]) => cs.map((c, i) => [`${file}#${i}`, file, i, c] as const));
  it.each(rows)("%s", (_key, file, i, c) => {
    expect(calls.get(file)?.[i] ?? "").not.toBe("");
    if (c.faultThrows) expect(calls.get(file)![i]).toMatch(/faultThrows: true/);
    if (c.via) expect([...new Set(c.via.flatMap((h) => callers(h, file)))].sort()).toEqual(Object.keys(c.shown).sort());
    for (const [labelFile, read] of Object.values(c.shown)) {
      for (const r of [read].flat()) expect(reaches(text.get(labelFile)!, r), `${labelFile}: ${r}`).toBe(true);
    }
    if (c.rendered) expect(readFileSync(join(ROOT, c.rendered), "utf8")).toMatch(/RelayError\(500/);
  });
});
