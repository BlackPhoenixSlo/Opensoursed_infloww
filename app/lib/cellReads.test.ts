import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import type { CellMap } from "./cellInbox";
import { CELL_FANOUT_TIMEOUT_MS, CellMapChanged, forgetCellMap, refreshCellMap } from "./cellMap";
import {
  CELL_PAGE_LIMIT, CELL_SKIP_PAGES, type CellCursor, type CellPart, chargebackLabel, chargebackPct, type CustomsResp, type FanInsightsPart,
  mergeByAccount, mergeCustoms, mergeFanInsights, mergeNewestFirst, mergeReportRevenue, mergeScriptsOverview,
  MIN_POPULATION, mergeTopFans, mergeTopTippers, PAID_MESSAGES, type PagedRoute, pagedAcrossCells, readFanInsightsCells, type ReportRevResp,
  SALES_RECORDS, SPEND_TIERS, spendingPowerLabel, sumFanInsightParts, TIPS_LIST,
} from "./cellReads";
import LABELS from "./__fixtures__/fan-insight-labels.json";
import type { FanInsights } from "@/hooks/useFanInsights";
import { acrossCells, oneOrAcrossCellsPartial } from "./cellStats";
import { relay, RelayError } from "./relay";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [
    { platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "onlyfans", account_id: "11", cell: "s02" },
    { platform: "onlyfans", account_id: "20", cell: "s03" },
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

afterEach(() => { cellsOn(false); forgetCellMap(); vi.restoreAllMocks(); vi.useRealTimers(); });

const custom = (account_id: string, fan_id: number, tipped_at: string | null) => ({ account_id, fan_id, tipped_at });

describe("mergeCustoms", () => {
  it.each([
    ["no Cells", [], [], 0],
    ["one Cell is identity", [[custom("10", 1, "2026-11-01T00:00:00")]], [custom("10", 1, "2026-11-01T00:00:00")], 1],
    ["oldest owed first across Cells, unknown age last (service key tipped_at or 9999)",
      [[custom("10", 1, "2026-11-03T00:00:00"), custom("11", 2, null)], [custom("20", 3, "2026-11-02T00:00:00")]],
      [custom("20", 3, "2026-11-02T00:00:00"), custom("10", 1, "2026-11-03T00:00:00"), custom("11", 2, null)], 3],
  ])("%s", (_name, parts, want, count) => {
    const got = mergeCustoms(parts.map((customs) => ({ customs, count: customs.length })));
    expect(got.customs).toEqual(want);
    expect(got.count).toBe(count);
  });

  it("untracked Creators concatenate in account order; absent reads as none", () => {
    const u = (account_id: string) => ({ account_id });
    expect(mergeCustoms([{ customs: [], untracked: [u("20")] }, { customs: [] }, { customs: [], untracked: [u("10")] }]).untracked)
      .toEqual([u("10"), u("20")]);
  });
});

describe("mergeByAccount (auto-follow stats)", () => {
  const row = (account_id: string, total: number) => ({ account_id, total });
  it.each([
    ["no Cells", [], []],
    ["code-point order like the service's sorted()", [[row("9", 1)], [row("10", 2), row("Z", 3)]], [row("10", 2), row("9", 1), row("Z", 3)]],
  ])("%s", (_name, parts, want) => {
    expect(mergeByAccount(parts.map((rows) => ({ rows }))).rows).toEqual(want);
  });
});

type Sale = { tx_id: number; occurred_at: string; account_id: string; share: number };
type Paid = { message_id: number; sent_at: string | null; account_id: string };

function fakeSales(rows: Sale[], limit: number) {
  const sorted = [...rows].sort((a, b) => (a.occurred_at < b.occurred_at ? 1 : a.occurred_at > b.occurred_at ? -1 : b.tx_id - a.tx_id));
  return (q: URLSearchParams) => {
    const beforeId = q.get("before_id");
    let start = 0;
    if (beforeId !== null) {
      start = sorted.findIndex((r) => r.tx_id === Number(beforeId));
      while (start < sorted.length && sorted[start].tx_id === Number(beforeId)) start++;
    }
    const page: Sale[] = [];
    let i = start;
    for (; i < sorted.length; i++) {
      if (page.length >= limit && sorted[i].tx_id !== page[page.length - 1].tx_id) break;
      page.push(sorted[i]);
    }
    return { rows: page, next_before_id: i < sorted.length ? page[page.length - 1].tx_id : null };
  };
}

function fakePaid(rows: Paid[]) {
  const key = (r: Paid) => `${r.sent_at ?? ""}|${String(r.message_id).padStart(12, "0")}`;
  const sorted = [...rows].sort((a, b) => (key(a) < key(b) ? 1 : -1));
  return (q: URLSearchParams) => {
    const limit = Number(q.get("limit"));
    const at = q.get("before_sent_at");
    const id = q.get("before_id");
    const after = id === null ? sorted
      : sorted.filter((r) => key(r) < `${at ?? ""}|${id.padStart(12, "0")}`);
    const page = after.slice(0, limit);
    return { rows: page, next_before_id: page.length === limit ? page[limit - 1].message_id : null,
      next_before_sent_at: page.length === limit ? page[limit - 1].sent_at : null };
  };
}

function rng(seed: number) {
  let x = seed;
  return () => (x = (x * 1103515245 + 12345) % 2 ** 31) / 2 ** 31;
}

function sales(n: number, seed: number): Sale[] {
  const rnd = rng(seed);
  const out: Sale[] = [];
  for (let id = 1; id <= n; id++) {
    const acct = ["10", "11", "20"][Math.floor(rnd() * 3)];
    const minute = String(Math.floor(rnd() * 40)).padStart(2, "0");
    const at = `2026-11-${String(1 + Math.floor(rnd() * 3)).padStart(2, "0")}T10:${minute}:00`;
    const shares = rnd() < 0.2 ? 2 : 1;
    for (let s = 0; s < shares; s++) out.push({ tx_id: id, occurred_at: at, account_id: acct, share: s });
  }
  return out;
}

function paid(n: number, seed: number): Paid[] {
  const rnd = rng(seed);
  return Array.from({ length: n }, (_, i) => ({
    message_id: i < 10 ? 5e15 + i : 1000 + i, account_id: ["10", "11", "20"][Math.floor(rnd() * 3)],
    sent_at: `2026-11-0${1 + Math.floor(rnd() * 3)}T10:${String(Math.floor(rnd() * 60)).padStart(2, "0")}:00`,
  }));
}

const cellOf = (a: string) => MAP.accounts.find((x) => x.account_id === a)!.cell;

async function pageToEnd<R extends { account_id: string }>(
  route: string, spec: PagedRoute<R>, all: R[], server: (rows: R[]) => (q: URLSearchParams) => { rows: R[]; next_before_id: number | null },
  qs: URLSearchParams,
): Promise<{ got: R[]; want: R[] }> {
  cellsOn(true);
  const single = server(all);
  const want: R[] = [];
  for (const q = new URLSearchParams(qs); ;) {
    const page = single(q);
    want.push(...page.rows);
    if (page.next_before_id == null) break;
    for (const [k, v] of Object.entries(spec.resume(page.rows[page.rows.length - 1]))) q.set(k, v);
  }
  const perCell = Object.fromEntries(MAP.cells.map((c) => [c, server(all.filter((r) => cellOf(r.account_id) === c))]));
  vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return Promise.resolve(MAP);
    expect(path.split("?")[0]).toBe(route);
    return Promise.resolve(perCell[ctx!.cellId!](new URLSearchParams(path.split("?")[1])));
  }) as typeof relay.get);
  const got: R[] = [];
  let cursor: CellCursor | null = null;
  let pages = 0;
  do {
    const page: { rows: R[]; next: CellCursor | null } = await pagedAcrossCells(route, spec, qs, cursor);
    expect(page.rows.length).toBeGreaterThan(0);
    got.push(...page.rows);
    cursor = page.next;
    pages++;
  } while (cursor && pages < 100);
  return { got, want };
}

describe("mergeNewestFirst / pagedAcrossCells", () => {
  const r = (tx_id: number, occurred_at: string, account_id: string, share = 0): Sale => ({ tx_id, occurred_at, account_id, share });
  const at = (id: number) => ({ before_id: String(id) });

  it("takes a Cell prefix when fractional timestamps straddle a page", () => {
    const newest = r(1, "2026-11-01T10:00:00.500000Z", "10");
    const oldest = r(2, "2026-11-01T10:00:00Z", "10");
    const middle = r(900, "2026-11-01T10:00:00.250Z", "20");
    const got = mergeNewestFirst(SALES_RECORDS, [
      { cell: "s02", rows: [newest, oldest], more: false },
      { cell: "s03", rows: [middle], more: false },
    ], {}, 2);
    expect(got).toEqual({ rows: [newest, middle], next: { s02: at(1), s03: null } });
  });

  it.each([
    ["no Cells: done", [], {}, 2, [], null],
    ["one done Cell, all rows taken", [{ cell: "s02", rows: [r(1, "a", "10")], more: false }], {}, 2, [1], null],
    ["newest first across Cells, cursor per Cell",
      [{ cell: "s02", rows: [r(5, "c", "10"), r(3, "a", "10")], more: true }, { cell: "s03", rows: [r(4, "b", "20"), r(2, "a", "20")], more: true }],
      {}, 2, [5, 4], { s02: at(5), s03: at(4) }],
    ["a split sale is never parted at the limit",
      [{ cell: "s02", rows: [r(5, "c", "10"), r(5, "c", "10", 1), r(3, "a", "10")], more: false }],
      {}, 1, [5, 5], { s02: at(5) }],
    ["a Cell with nothing taken keeps its cursor; an empty done Cell closes",
      [{ cell: "s02", rows: [r(9, "z", "10")], more: true }, { cell: "s03", rows: [r(1, "a", "20")], more: true },
        { cell: "s04", rows: [], more: false }],
      { s03: at(7) }, 1, [9], { s02: at(9), s03: at(7), s04: null }],
    ["equal time and id on two Cells: higher account first, both kept apart",
      [{ cell: "s02", rows: [r(4, "b", "10")], more: false }, { cell: "s03", rows: [r(4, "b", "20")], more: false }],
      {}, 1, [4], { s03: null }],
  ])("%s", (_name, parts, cursor, limit, ids, next) => {
    const got = mergeNewestFirst(SALES_RECORDS, parts as CellPart<Sale>[], cursor as CellCursor["positions"], limit);
    expect(got.rows.map((x) => x.tx_id)).toEqual(ids);
    expect(got.next).toEqual(next);
  });

  it("tie-breaks Fansly message ids above 2^53 exactly as strings in descending order", () => {
    const rowA = { message_id: "900539700124344401", sent_at: "2026-12-20T12:00:00Z", account_id: "900539700124344320" };
    const rowB = { message_id: "900539700124344402", sent_at: "2026-12-20T12:00:00Z", account_id: "900539700124344320" };
    const got = mergeNewestFirst(PAID_MESSAGES, [
      { cell: "s02", rows: [rowA], more: false },
      { cell: "s03", rows: [rowB], more: false },
    ], {}, 2);
    expect(got.rows.map((x) => x.message_id)).toEqual(["900539700124344402", "900539700124344401"]);
  });

  it.each([1, 2, 3, 4])("sales records: paging every Cell to the end equals the single relay (seed %i)", async (seed) => {
    const { got, want } = await pageToEnd("/admin/stats/sales-records", SALES_RECORDS, sales(180, seed),
      (rows) => fakeSales(rows, CELL_PAGE_LIMIT), new URLSearchParams({ kind: "tip" }));
    expect(got.map((row) => row.occurred_at)).toEqual(want.map((row) => row.occurred_at));
    expect([...got].sort((a, b) => a.tx_id - b.tx_id)).toEqual([...want].sort((a, b) => a.tx_id - b.tx_id));
  });

  const moved = (m: CellMap, gen: number): CellMap => ({ ...m, placement_gen: gen, cells: [...m.cells, "s04"],
    accounts: m.accounts.map((a) => a.account_id === "10" ? { ...a, cell: "s04" } : a) });

  it("a saved cursor re-anchors after a Creator moves to a new Cell: next pages continue, nothing repeated or skipped", async () => {
    cellsOn(true);
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    const route = "/admin/stats/sales-records";
    const qs = new URLSearchParams({ limit: "1" });
    const rows = [r(3, "c", "10"), r(2, "b", "10"), r(1, "a", "10")];
    const initialPlacement = { ...MAP, accounts: MAP.accounts.filter((a) => a.account_id !== "11") };
    let placement = initialPlacement;
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(placement);
      const owner = placement.accounts.find((a) => a.account_id === "10")?.cell;
      return Promise.resolve(fakeSales(ctx?.cellId === owner ? rows : [], 1)(new URL(path, "http://test").searchParams));
    }) as typeof relay.get);
    const first = await pagedAcrossCells(route, SALES_RECORDS, qs, null);
    expect(first.rows).toEqual([rows[0]]);
    placement = moved(initialPlacement, 2);
    now.mockReturnValue(11_000);
    const second = await pagedAcrossCells(route, SALES_RECORDS, qs, JSON.parse(JSON.stringify(first.next)));
    expect(second.rows).toEqual([rows[1]]);
    expect(second.failedCells).toBeUndefined();
    const third = await pagedAcrossCells(route, SALES_RECORDS, qs, second.next);
    expect(third.rows).toEqual([rows[2]]);
    expect(third.next).toBeNull();
  });

  it.each([1, 2, 3, 4])("a Creator answered by both old and new Cell mid-move: every row exactly once (move after page %i)", async (at) => {
    cellsOn(true);
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    const all = sales(90, at);
    const qs = new URLSearchParams({ limit: "7" });
    const want: Sale[] = [];
    for (const q = new URLSearchParams(qs); ;) {
      const page = fakeSales(all, 7)(q);
      want.push(...page.rows);
      if (page.next_before_id == null) break;
      q.set("before_id", String(page.next_before_id));
    }
    let placement = MAP;
    const holds: Record<string, string[]> = { s02: ["10", "11"], s03: ["20"], s04: ["10"] };
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(placement);
      const q = new URL(path, "http://test").searchParams;
      return Promise.resolve(fakeSales(all.filter((s) => holds[ctx!.cellId!].includes(s.account_id)), Number(q.get("limit")))(q));
    }) as typeof relay.get);
    const got: Sale[] = [];
    let cursor: CellCursor | null = null;
    for (let page = 1; page < 100; page++) {
      const res: { rows: Sale[]; next: CellCursor | null; failedCells?: string[] } = await pagedAcrossCells<Sale>(
        "/admin/stats/sales-records", SALES_RECORDS, qs, cursor && JSON.parse(JSON.stringify(cursor)));
      expect(res.failedCells).toBeUndefined();
      got.push(...res.rows);
      cursor = res.next;
      if (!cursor) break;
      if (page === at) {
        placement = moved(MAP, 2);
        now.mockReturnValue(20_000);
      }
    }
    const byId = (a: Sale, b: Sale) => a.tx_id - b.tx_id || a.share - b.share;
    expect([...got].sort(byId)).toEqual([...want].sort(byId));
    expect(got.map((s) => s.occurred_at)).toEqual(want.map((s) => s.occurred_at));
  });

  it("a newly joined Cell deep in a scroll pages from the top at most CELL_SKIP_PAGES times, then reads as degraded", async () => {
    cellsOn(true);
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    const tens = Array.from({ length: 12 }, (_, i) => r(100 - i, `2026-11-02T10:${String(59 - i)}:00`, "10"));
    const twenty = r(1, "2026-11-01T10:00:00", "20");
    let placement: CellMap = { ...MAP, accounts: MAP.accounts.filter((a) => a.account_id !== "11") };
    const get = vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(placement);
      const q = new URL(path, "http://test").searchParams;
      return Promise.resolve(fakeSales(ctx!.cellId === "s03" ? [twenty] : tens, 1)(q));
    }) as typeof relay.get);
    const qs = new URLSearchParams({ limit: "1" });
    let cursor: CellCursor | null = null;
    for (let i = 0; i < CELL_SKIP_PAGES + 2; i++) cursor = (await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, qs, cursor)).next;
    placement = moved(placement, 2);
    now.mockReturnValue(20_000);
    get.mockClear();
    const page = await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, qs, cursor);
    expect(page.failedCells).toEqual(["s04"]);
    expect(page.rows).toEqual([twenty]);
    expect(get.mock.calls.filter(([, ctx]) => (ctx as { cellId?: string } | undefined)?.cellId === "s04")).toHaveLength(CELL_SKIP_PAGES);
    expect(page.next).toBeNull();
  });

  it("the Cell map changing during a page read is retried once and the page returned", async () => {
    cellsOn(true);
    vi.spyOn(Date, "now").mockReturnValue(10_000);
    let changed = false;
    const row = r(2, "2026-11-02T10:00:00", "10");
    const get = vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return changed ? moved(MAP, 2) : MAP;
      if (ctx?.cellId === "s03" && !changed) {
        changed = true;
        await refreshCellMap(true);
      }
      return { rows: ctx?.cellId === "s03" ? [] : [row], next_before_id: null };
    }) as typeof relay.get);
    const page = await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, new URLSearchParams({ limit: "10" }), null);
    expect(page.rows).toEqual([row]);
    expect(get.mock.calls.filter(([path]) => path === "/auth/cells")).toHaveLength(2);
  });

  it("one timed-out Cell: the page is returned with that Cell degraded and its cursor closed", async () => {
    cellsOn(true);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const row = r(2, "2026-11-02T10:00:00", "10");
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      if (ctx?.cellId === "s03") return new Promise(() => {});
      return Promise.resolve({ rows: [row], next_before_id: 2 });
    }) as typeof relay.get);
    const p = pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, new URLSearchParams({ limit: "1" }), null);
    await vi.advanceTimersByTimeAsync(CELL_FANOUT_TIMEOUT_MS);
    const page = await p;
    vi.useRealTimers();
    expect(page.rows).toEqual([row]);
    expect(page.failedCells).toEqual(["s03"]);
    expect(page.next?.positions).toMatchObject({ s02: { before_id: "2" }, s03: null });
  });

  it("the last active Cell timing out deep in a scroll degrades the page instead of failing the loaded list", async () => {
    cellsOn(true);
    const ten = r(9, "2026-11-02T12:00:00", "10");
    const twenties = [r(3, "2026-11-02T11:00:00", "20"), r(2, "2026-11-02T10:00:00", "20"), r(1, "2026-11-02T09:00:00", "20")];
    let hang = false;
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      if (ctx?.cellId === "s02") return Promise.resolve({ rows: [ten], next_before_id: null });
      if (hang) return new Promise(() => {});
      return Promise.resolve(fakeSales(twenties, 1)(new URL(path, "http://test").searchParams));
    }) as typeof relay.get);
    const qs = new URLSearchParams({ limit: "1" });
    const first = await pagedAcrossCells<Sale>("/admin/stats/sales-records", SALES_RECORDS, qs, null);
    const second = await pagedAcrossCells<Sale>("/admin/stats/sales-records", SALES_RECORDS, qs, first.next);
    expect([...first.rows, ...second.rows]).toEqual([ten, twenties[0]]);
    hang = true;
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const p = pagedAcrossCells<Sale>("/admin/stats/sales-records", SALES_RECORDS, qs, second.next);
    await vi.advanceTimersByTimeAsync(CELL_FANOUT_TIMEOUT_MS);
    expect(await p).toEqual({ rows: [], next: null, failedCells: ["s03"] });
  });

  it("a Cell answering 500 with a JSON body reads as degraded, not a failed scroll", async () => {
    cellsOn(true);
    const row = r(2, "2026-11-02T10:00:00", "10");
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      if (ctx?.cellId === "s03") return Promise.reject(new RelayError(500, { error: "boom" }));
      return Promise.resolve({ rows: [row], next_before_id: null });
    }) as typeof relay.get);
    const page = await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, new URLSearchParams({ limit: "10" }), null);
    expect(page.rows).toEqual([row]);
    expect(page.failedCells).toEqual(["s03"]);
  });

  async function scroll<R>(route: string, spec: PagedRoute<R>, qs: URLSearchParams, change: (page: number) => void) {
    const got: R[] = [];
    const failed = new Set<string>();
    let cursor: CellCursor | null = null;
    for (let page = 1; page < 200; page++) {
      const res: Awaited<ReturnType<typeof pagedAcrossCells<R>>> = await pagedAcrossCells<R>(route, spec, qs, cursor);
      got.push(...res.rows);
      for (const c of res.failedCells ?? []) failed.add(c);
      cursor = res.next;
      if (!cursor) break;
      change(page);
    }
    return { got, failed: [...failed] };
  }

  it("an unchanged Cell deep in a scroll keeps its place across a move: nothing lost, nothing degraded", async () => {
    cellsOn(true);
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    const twenty = Array.from({ length: 40 }, (_, i) => r(1000 - i, `2026-11-03T10:${String(59 - i).padStart(2, "0")}:00`, "20"));
    const older = [r(5, "2026-11-01T10:05:00", "10"), r(4, "2026-11-01T10:04:00", "11"), r(3, "2026-11-01T10:03:00", "10")];
    const all = [...twenty, ...older];
    let placement = MAP;
    const holds: Record<string, string[]> = { s02: ["10", "11"], s03: ["20"], s04: ["10"] };
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(placement);
      const q = new URL(path, "http://test").searchParams;
      return Promise.resolve(fakeSales(all.filter((s) => holds[ctx!.cellId!].includes(s.account_id)), 1)(q));
    }) as typeof relay.get);
    const { got, failed } = await scroll("/admin/stats/sales-records", SALES_RECORDS, new URLSearchParams({ limit: "1" }), (page) => {
      if (page === 3 * CELL_SKIP_PAGES) { placement = moved(MAP, 2); now.mockReturnValue(20_000); }
    });
    expect(failed).toEqual([]);
    expect(got.map((s) => s.tx_id)).toEqual(all.map((s) => s.tx_id));
  });

  it("tips page by id, not time: a placement change resets the list instead of filtering", async () => {
    cellsOn(true);
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    const tip = (transaction_id: number, minute: number) => ({ transaction_id, account_id: "10", occurred_at: `2026-11-01T10:${minute}:00Z` });
    const tips = [tip(3, 10), tip(2, 20), tip(1, 5)];
    let placement: CellMap = { ...MAP, accounts: MAP.accounts.filter((a) => a.account_id === "10") };
    vi.spyOn(relay, "get").mockImplementation(((path: string) => {
      if (path === "/auth/cells") return Promise.resolve(placement);
      const before = new URL(path, "http://test").searchParams.get("before_id");
      const page = tips.filter((t) => before === null || t.transaction_id < Number(before)).slice(0, 1);
      return Promise.resolve({ rows: page, next_before_id: page.length && page[0].transaction_id > 1 ? page[0].transaction_id : null });
    }) as typeof relay.get);
    const qs = new URLSearchParams({ limit: "1" });
    const first = await pagedAcrossCells("/admin/tips-list", TIPS_LIST, qs, null);
    expect(first.rows).toEqual([tips[0]]);
    placement = moved(placement, 2);
    now.mockReturnValue(20_000);
    expect(await pagedAcrossCells("/admin/tips-list", TIPS_LIST, qs, first.next)).toEqual({ rows: [], next: null, reset: true });
  });

  it("a grant change (not a placement change) resets the list", async () => {
    cellsOn(true);
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    let placement = MAP;
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(placement);
      const rows = [r(3, "c", "10"), r(2, "b", "10"), r(1, "a", "20")].filter((s) => cellOf(s.account_id) === ctx!.cellId);
      return Promise.resolve(fakeSales(rows, 1)(new URL(path, "http://test").searchParams));
    }) as typeof relay.get);
    const qs = new URLSearchParams({ limit: "1" });
    const first = await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, qs, null);
    placement = { ...MAP, grant_gen: 2, accounts: MAP.accounts.filter((a) => a.account_id !== "20") };
    now.mockReturnValue(20_000);
    expect(await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, qs, first.next)).toEqual({ rows: [], next: null, reset: true });
  });

  it("a failed Cell stays failed and labelled on every later page, across a move, and is not re-read", async () => {
    cellsOn(true);
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    let placement = MAP;
    const tens = Array.from({ length: 6 }, (_, i) => r(100 - i, `2026-11-02T10:0${9 - i}:00`, "10"));
    const get = vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(placement);
      if (ctx?.cellId === "s03") return Promise.reject(new RelayError(502, "bad gateway"));
      return Promise.resolve(fakeSales(tens, 1)(new URL(path, "http://test").searchParams));
    }) as typeof relay.get);
    const qs = new URLSearchParams({ limit: "1" });
    const pages: string[][] = [];
    const { got } = await scroll("/admin/stats/sales-records", SALES_RECORDS, qs, (page) => {
      if (page === 3) { placement = moved(MAP, 2); now.mockReturnValue(20_000); }
    });
    expect(got).toEqual(tens);
    let cursor: CellCursor | null = null;
    placement = MAP;
    now.mockReturnValue(30_000);
    get.mockClear();
    do {
      const res: Awaited<ReturnType<typeof pagedAcrossCells<Sale>>> = await pagedAcrossCells<Sale>("/admin/stats/sales-records", SALES_RECORDS, qs, cursor);
      pages.push(res.failedCells ?? []);
      cursor = res.next;
      if (pages.length === 2) {
        const m = moved(MAP, 3);
        placement = { ...m, accounts: m.accounts.map((a) => a.account_id === "11" ? { ...a, cell: "s03" } : a) };
        now.mockReturnValue(40_000);
      }
    } while (cursor);
    expect(pages.every((f) => f.includes("s03"))).toBe(true);
    expect(get.mock.calls.filter(([, ctx]) => (ctx as { cellId?: string } | undefined)?.cellId === "s03")).toHaveLength(1);
  });

  it("re-anchoring compares microseconds: an older sale in the same millisecond is not dropped", async () => {
    cellsOn(true);
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    const rows = [r(1, "2026-11-01T10:00:00.000900", "10"), r(2, "2026-11-01T10:00:00.000100", "10")];
    let placement: CellMap = { ...MAP, accounts: MAP.accounts.filter((a) => a.account_id === "10") };
    vi.spyOn(relay, "get").mockImplementation(((path: string) => {
      if (path === "/auth/cells") return Promise.resolve(placement);
      return Promise.resolve(fakeSales(rows, 1)(new URL(path, "http://test").searchParams));
    }) as typeof relay.get);
    const qs = new URLSearchParams({ limit: "1" });
    const first = await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, qs, null);
    expect(first.rows).toEqual([rows[0]]);
    placement = moved(placement, 2);
    now.mockReturnValue(20_000);
    expect((await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, qs, first.next)).rows).toEqual([rows[1]]);
  });

  it("a Cell map that keeps changing is retried once, then the typed CellMapChanged reaches the caller", async () => {
    cellsOn(true);
    vi.spyOn(Date, "now").mockReturnValue(10_000);
    let gen = 1;
    const get = vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return { ...MAP, placement_gen: gen };
      if (ctx?.cellId === "s03") { gen++; await refreshCellMap(true); }
      return { rows: [], next_before_id: null };
    }) as typeof relay.get);
    await expect(pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, new URLSearchParams({ limit: "1" }), null))
      .rejects.toBeInstanceOf(CellMapChanged);
    expect(get.mock.calls.filter(([path]) => path === "/auth/cells")).toHaveLength(3);
  });

  it.each([1, 2, 3])("paid messages: (sent_at, id) keyset across Cells equals the single relay (seed %i)", async (seed) => {
    const { got, want } = await pageToEnd("/admin/paid-messages", PAID_MESSAGES, paid(130, seed), fakePaid,
      new URLSearchParams({ limit: "20" }));
    expect(got.map((row) => row.sent_at)).toEqual(want.map((row) => row.sent_at));
    expect([...got].sort((a, b) => a.message_id - b.message_id)).toEqual([...want].sort((a, b) => a.message_id - b.message_id));
  });

  it("orders tips across Cells by time even when transaction IDs overlap", () => {
    const tip = (transaction_id: number, account_id: string, minute: number) => ({
      transaction_id, account_id, occurred_at: `2026-11-01T10:0${minute}:00Z`,
    });
    const first = tip(5, "10", 3);
    const second = tip(900, "20", 2);
    const third = tip(5, "20", 1);
    expect(mergeNewestFirst(TIPS_LIST, [
      { cell: "s02", rows: [first], more: false },
      { cell: "s03", rows: [second, third], more: false },
    ], {}, 2)).toEqual({ rows: [first, second], next: { s02: null, s03: at(900) } });
  });

  it("tips list: timestamp merge keeps every Cell cursor independent", async () => {
    const tips = Array.from({ length: 75 }, (_, i) => ({ transaction_id: 900 - i * 3, account_id: ["10", "20", "11"][i % 3], occurred_at: new Date(1_800_000_000_000 - i * 1000).toISOString() }));
    const server = (rows: typeof tips) => (q: URLSearchParams) => {
      const limit = Number(q.get("limit"));
      const before = q.get("before_id");
      const page = rows.filter((t) => before === null || t.transaction_id < Number(before))
        .sort((a, b) => b.transaction_id - a.transaction_id).slice(0, limit);
      return { rows: page, next_before_id: page.length === limit ? page[limit - 1].transaction_id : null };
    };
    const { got, want } = await pageToEnd("/admin/tips-list", TIPS_LIST, tips, server, new URLSearchParams({ limit: "25" }));
    expect(got).toEqual(want);
  });

  it("pagedAcrossCells: one reloading Cell (502) returns surviving rows + failedCells and closes failed Cell cursor", async () => {
    cellsOn(true);
    const row1 = r(2, "2026-11-02T10:00:00", "10");
    const row2 = r(1, "2026-11-01T10:00:00", "10");
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      if (ctx?.cellId === "s03") return Promise.reject(new RelayError(502, "bad gateway"));
      return Promise.resolve({ rows: [row1], next_before_id: 2 });
    }) as typeof relay.get);
    const page1 = await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, new URLSearchParams({ limit: "1" }), null);
    expect(page1.rows).toEqual([row1]);
    expect(page1.failedCells).toEqual(["s03"]);
    expect(page1.next?.positions).toEqual({ s02: { before_id: "2" }, s03: null });
    expect(row2.tx_id).toBe(1);
  });

  it.each([
    ["a tag spanning Cells asks each Cell only for the Creators it holds", ["10", "20"], { s02: ["10"], s03: ["20"] }],
    ["a Cell holding none of the asked Creators is skipped", ["10", "11"], { s02: ["10", "11"] }],
  ])("pagedAcrossCells: %s", async (_name, ids, asked) => {
    cellsOn(true);
    const seen: Record<string, string[]> = {};
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      const want = new URL(path, "http://test").searchParams.getAll("account_id");
      seen[ctx!.cellId!] = want;
      if (want.some((id) => cellOf(id) !== ctx!.cellId)) return Promise.reject(new RelayError(404, "not here"));
      return Promise.resolve({ rows: want.map((id, i) => r(i + 1, `2026-11-0${i + 1}T10:00:00`, id)), next_before_id: null });
    }) as typeof relay.get);
    const qs = new URLSearchParams({ limit: "10" });
    for (const id of ids) qs.append("account_id", id);
    const page = await pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, qs, null);
    expect(seen).toEqual(asked);
    expect(page.rows.map((x) => x.account_id).sort()).toEqual([...ids].sort());
    expect(page.next).toBeNull();
  });

  it("pagedAcrossCells: throws when all Cells fail", async () => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      return Promise.reject(new RelayError(503, "unavailable"));
    }) as typeof relay.get);
    await expect(pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, new URLSearchParams({ limit: "10" }), null))
      .rejects.toThrow(RelayError);
  });

  it.each([401, 403, 409])("pagedAcrossCells: re-throws %i refusal instead of degrading to failedCells", async (status) => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      if (ctx?.cellId === "s03") return Promise.reject(new RelayError(status, { error: "refused" }));
      return Promise.resolve({ rows: [r(2, "2026-11-02T10:00:00", "10")], next_before_id: null });
    }) as typeof relay.get);
    await expect(pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, new URLSearchParams({ limit: "10" }), null))
      .rejects.toMatchObject({ status });
  });

  it("pagedAcrossCells: aborts promptly when outer signal cancels a hanging Cell", async () => {
    cellsOn(true);
    const ac = new AbortController();
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return Promise.resolve(MAP);
      if (ctx?.cellId === "s03") return new Promise(() => {});
      return Promise.resolve({ rows: [r(2, "2026-11-02T10:00:00", "10")], next_before_id: null });
    }) as typeof relay.get);
    const p = pagedAcrossCells("/admin/stats/sales-records", SALES_RECORDS, new URLSearchParams({ limit: "10" }), null, ac.signal);
    await Promise.resolve();
    ac.abort(new DOMException("cancelled", "AbortError"));
    await expect(p).rejects.toMatchObject({ name: "AbortError" });
  });
});

describe("mergeTopTippers", () => {
  const t = (account_id: string, total_cents: number, rank = 0) => ({ account_id, total_cents, rank });
  it.each([
    ["no Cells", [], 3, []],
    ["re-ranked by total across Cells, cut to the limit", [[t("10", 500, 1), t("10", 100, 2)], [t("20", 300, 1)]], 2,
      [t("10", 500, 1), t("20", 300, 2)]],
  ])("%s", (_name, parts, limit, want) => {
    expect(mergeTopTippers(limit)(parts.map((rows) => ({ rows }))).rows).toEqual(want);
  });
  it("sums per-currency subtotals across Cells", () => {
    const sub = (currency: string, cents: number) => ({ currency, cents });
    const out = mergeTopTippers(3)([{ rows: [], subtotals: [sub("USD", 5), sub("EUR", 261)] }, { rows: [], subtotals: [sub("EUR", 9)] }]);
    expect(out.subtotals).toEqual([sub("USD", 5), sub("EUR", 270)]);
    expect(mergeTopTippers(3)([{ rows: [] }]).subtotals).toBeUndefined();
  });
  it.each([
    ["Cells disagree: only the USD Cell's fans rank", [{ rows: [t("10", 500, 1)], currency: "USD" }, { rows: [t("20", 26100, 1)], currency: "EUR" }],
      { rows: [t("10", 500, 1)], currency: null }],
    ["Cells agree: one ranking in that currency", [{ rows: [t("20", 900, 1)], currency: "EUR" }, { rows: [t("21", 26100, 1)], currency: "EUR" }],
      { rows: [t("21", 26100, 1), t("20", 900, 2)], currency: "EUR" }],
  ])("%s", (_name, parts, want) => {
    expect(mergeTopTippers(3)(parts)).toEqual(want);
  });
});

describe("mergeTopFans", () => {
  const f = (fan_id: number, total_cents: number) => ({ fan_id, total_cents });
  it.each([
    ["Cells disagree: only the USD Cell's fans rank", [{ top_fans: [f(1, 500)], currency: "USD" }, { top_fans: [f(2, 26100)], currency: "EUR" }],
      { top_fans: [f(1, 500)], currency: null }],
    ["Cells agree: one ranking in that currency", [{ top_fans: [f(1, 900)], currency: "EUR" }, { top_fans: [f(2, 26100)], currency: "EUR" }],
      { top_fans: [f(2, 26100), f(1, 900)], currency: "EUR" }],
    ["no USD Cell: the commonest currency's fans rank alone", [{ top_fans: [f(1, 900)], currency: "BRL" }, { top_fans: [f(2, 26100)], currency: "EUR" },
      { top_fans: [f(3, 400)], currency: "BRL" }], { top_fans: [f(1, 900), f(3, 400)], currency: null }],
    ["no USD Cell, tie: code-point order picks one currency", [{ top_fans: [f(1, 900)], currency: "EUR" }, { top_fans: [f(2, 26100)], currency: "BRL" }],
      { top_fans: [f(2, 26100)], currency: null }],
  ])("%s", (_name, parts, want) => {
    expect(mergeTopFans(3)(parts)).toEqual(want);
  });
});

describe("mergeReportRevenue (Creator reports, every Creator)", () => {
  const k = (kind: string, total_cents: number, net_cents = total_cents) => ({ kind, total_cents, count: 1, net_cents });
  it.each([
    ["kind rows sum, service order (-total, kind)",
      [{ rows: [{ day: null, ...k("tip", 100) }] }, { rows: [{ day: null, ...k("tip", 50) }, { day: null, ...k("ppv", 120) }] }],
      { rows: [{ day: null, kind: "tip", total_cents: 150, count: 2, net_cents: 150 }, { day: null, ...k("ppv", 120) }] }],
    ["day rows sum with nested kinds, day order",
      [{ rows: [{ day: "2026-11-02", kind: null, total_cents: 10, count: 1, by_kind: [k("tip", 10)] }] },
        { rows: [{ day: "2026-11-01", kind: null, total_cents: 5, count: 1, by_kind: [k("ppv", 5)] },
          { day: "2026-11-02", kind: null, total_cents: 30, count: 1, by_kind: [k("ppv", 30)] }] }],
      { rows: [{ day: "2026-11-01", kind: null, total_cents: 5, count: 1, by_kind: [k("ppv", 5)] },
        { day: "2026-11-02", kind: null, total_cents: 40, count: 2, by_kind: [k("ppv", 30), k("tip", 10)] }] }],
    ["hour-of-week slots sum, weekday then hour",
      [{ rows: [{ weekday: 2, hour: 1, total_cents: 7, count: 1 }] },
        { rows: [{ weekday: 1, hour: 23, total_cents: 3, count: 1 }, { weekday: 2, hour: 1, total_cents: 1, count: 1 }] }],
      { rows: [{ weekday: 1, hour: 23, total_cents: 3, count: 1 }, { weekday: 2, hour: 1, total_cents: 8, count: 2 }] }],
    ["history gap days add up; absent stays absent", [{ rows: [], history_missing_days: 2 }, { rows: [], history_missing_days: 3 }],
      { rows: [], history_missing_days: 5 }],
    ["no gap field anywhere", [{ rows: [] }, { rows: [] }], { rows: [] }],
    ["uncounted entries from every Cell, any currency",
      [{ rows: [], currency: "USD", uncounted: { a: { state: "read", as_of: "2026-11-01T00:00:00Z", events: 2, reasons: { unknown_amount: 2 } } } },
        { rows: [], currency: "EUR", uncounted: { b: { state: "not_read_yet", as_of: null, events: null, reasons: {} } } }],
      { rows: [], currency: null, uncounted: { a: { state: "read", as_of: "2026-11-01T00:00:00Z", events: 2, reasons: { unknown_amount: 2 } },
        b: { state: "not_read_yet", as_of: null, events: null, reasons: {} } } }],
    ["Cells disagree on currency: USD rows only, currency null",
      [{ rows: [{ day: "2026-11-01", kind: null, total_cents: 5, count: 1 }], currency: "USD" },
        { rows: [{ day: "2026-11-01", kind: null, total_cents: 261, count: 1 }], currency: "EUR" }],
      { rows: [{ day: "2026-11-01", kind: null, total_cents: 5, count: 1 }], currency: null }],
    ["a $1 USD Cell and a €50 EUR-only Cell: the EUR subtotal survives the merge",
      [{ rows: [{ day: null, ...k("tip", 100) }], currency: "USD", subtotals: [{ currency: "USD", cents: 100, net_cents: 80 }] },
        { rows: [], currency: "USD", subtotals: [{ currency: "USD", cents: 0, net_cents: 0 }, { currency: "EUR", cents: 5000, net_cents: 4000 }] }],
      { rows: [{ day: null, ...k("tip", 100) }], currency: "USD",
        subtotals: [{ currency: "USD", cents: 100, net_cents: 80 }, { currency: "EUR", cents: 5000, net_cents: 4000 }] }],
  ])("%s", (_name, parts, want) => {
    expect(mergeReportRevenue(parts as ReportRevResp[])).toEqual(want);
  });
});

type Customs = CustomsResp<{ tipped_at: string | null }, { account_id: string }>;
type Rows = { rows: { account_id: string; total: number }[] };

describe("acrossCells on the 143 routes", () => {
  it("env unset: customs and auto-follow stats are the plain main read", async () => {
    const get = vi.spyOn(relay, "get").mockResolvedValue({ customs: [], rows: [] });
    await acrossCells<Customs>("/admin/customs", mergeCustoms);
    await acrossCells<Rows>("/admin/auto-follow/stats?tz=UTC", mergeByAccount, { priority: "background" });
    expect(get.mock.calls).toEqual([["/admin/customs", undefined], ["/admin/auto-follow/stats?tz=UTC", { priority: "background" }]]);
  });
});

describe("mergeScriptsOverview (Scripts, all models)", () => {
  it.each([
    ["no Cells", [], { accounts: [], sequences: [], tags: [] }],
    ["per-Creator counts union by name, names sorted, Creators kept once", [
      { accounts: [{ id: "10" }, { id: "11" }], sequences: [{ name: "b", per_account: { "10": 2 } }], tags: [{ name: "vip", per_account: { "10": 1 } }] },
      { accounts: [{ id: "20" }, { id: "10" }], sequences: [{ name: "a", per_account: { "20": 1 } }, { name: "b", per_account: { "20": 4 } }], tags: [] },
    ], {
      accounts: [{ id: "10" }, { id: "11" }, { id: "20" }],
      sequences: [{ name: "a", per_account: { "20": 1 } }, { name: "b", per_account: { "10": 2, "20": 4 } }],
      tags: [{ name: "vip", per_account: { "10": 1 } }],
    }],
  ])("%s", (_n, parts, want) => {
    expect(mergeScriptsOverview(parts)).toEqual(want);
  });
});

describe("mergeTopFans", () => {
  it("re-ranks by total across Cells, cut to limit", () => {
    const fan = (fan_id: number, total_cents: number) => ({ fan_id, total_cents });
    expect(mergeTopFans<ReturnType<typeof fan>>(2)([{ top_fans: [fan(1, 5), fan(2, 1)] }, { top_fans: [fan(3, 9)] }, {}]).top_fans)
      .toEqual([fan(3, 9), fan(1, 5)]);
  });
});

describe("oneOrAcrossCellsPartial", () => {
  const route = (path: string, _ctx?: unknown) => path === "/auth/cells" ? MAP : {};

  it("keeps healthy Cells' rows and identifies the failed Cell", async () => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) =>
      path !== "/admin/x" ? Promise.resolve(route(path, ctx))
        : ctx?.cellId === "s03" ? Promise.reject(new RelayError(502, "bad gateway")) : Promise.resolve({ ids: [ctx?.cellId] })) as typeof relay.get);
    const out = await oneOrAcrossCellsPartial<{ ids: string[] }>(
      "/admin/x", null, (parts) => ({ ids: parts.flatMap((p) => p.ids) }));
    expect(out.ids).not.toContain("s03");
    expect(out.ids.length).toBeGreaterThan(0);
    expect(out.failedCells).toEqual(["s03"]);
  });
});

describe("fan insights across Cells", () => {
  const part = (spend: number, held: boolean, population: number, paid: number, rev = 0): FanInsightsPart =>
    ({ spend_30d_cents: spend, held, population, has_history: true, paid_cents: paid, reversed_cents: rev });
  const local = (currency = "USD"): FanInsights => ({
    spending_power: { label: "Insufficient Data", spend_30d_cents: 6000, population: 2 },
    chargeback_risk: { label: "Low", pct: 0, paid_cents: 6000, reversed_cents: 0, currency },
    ppv_recent: { count: 0, bought: 0, buy_rate_pct: null, highest_cents: null, lowest_cents: null, currency },
  });

  it.each(LABELS.spending_power.map((c) => [c.args, c.label] as const))("spending power %j is %s like the relay", (args, label) => {
    expect(spendingPowerLabel(...(args as [number, number, number, boolean]))).toBe(label);
  });

  it.each(LABELS.chargeback.map((c) => [c.args, c.pct, c.label] as const))("chargeback %j is %s%% %s like the relay", (args, pct, label) => {
    expect(chargebackPct(...(args as [number, number]))).toBe(pct);
    expect(chargebackLabel(pct)).toBe(label);
  });

  it("tiers, min population and chargeback cuts match fan_insights_api.py", () => {
    const py = readFileSync(resolve(__dirname, "../../service/fan_insights_api.py"), "utf8");
    const tiers = /^_TIERS = \(([\s\S]*?)\)\n/m.exec(py)![1];
    expect(SPEND_TIERS).toEqual([...tiers.matchAll(/\(([\d.]+), "([^"]+)"\)/g)].map((m) => [Number(m[1]), m[2]]));
    expect(MIN_POPULATION).toBe(Number(/^_MIN_POPULATION = (\d+)$/m.exec(py)![1]));
    const cuts = [...py.matchAll(/if pct > ([\d.]+):\n\s+return "(\w+)"/g)].map((m) => [Number(m[1]), m[2]] as const);
    expect(cuts.map(([, label]) => label)).toEqual(["High", "Medium"]);
    for (const [cut, label] of cuts) {
      expect(chargebackLabel(cut + 0.01)).toBe(label);
      expect(chargebackLabel(cut)).not.toBe(label);
    }
  });

  it.each([
    ["sweep fixture equals the Box", [part(6000, true, 2, 6000), part(8000, true, 2, 8500, 500)], 14000, 3, 14500, 500],
    ["fan on one Cell keeps every Cell's population", [part(3500, true, 2, 3500), part(0, false, 2, 0)], 3500, 4, 3500, 0],
    ["no Cell holds the fan", [part(0, false, 5, 0), part(0, false, 7, 0)], 0, 12, 0, 0],
  ])("%s", (_n, parts, spend, population, paid, rev) => {
    expect(sumFanInsightParts(parts)).toEqual({ spend_30d_cents: spend, held: spend > 0, population, has_history: true,
      paid_cents: paid, reversed_cents: rev });
  });

  it("merged numbers and labels replace the local ones", () => {
    const m = mergeFanInsights(local(), { sum: sumFanInsightParts([part(6000, true, 14, 6000), part(8000, true, 14, 8500, 500)]), above: 10 });
    expect(m.spending_power).toEqual({ label: "Top 50%", spend_30d_cents: 14000, population: 27 });
    expect(m.chargeback_risk).toEqual({ label: "Low", pct: 3.4, paid_cents: 14500, reversed_cents: 500, currency: "USD" });
    expect(m.failedCells).toBeUndefined();
  });

  it("a failed Cell keeps the local numbers and flags it", () => {
    expect(mergeFanInsights(local(), { failedCells: ["s03"] })).toEqual({ ...local(), failedCells: ["s03"] });
    expect(mergeFanInsights(local(), undefined)).toEqual(local());
  });

  it("non-USD keeps local spending power and sums chargebacks", () => {
    const m = mergeFanInsights(local("EUR"), { sum: sumFanInsightParts([part(0, false, 0, 1000), part(0, false, 0, 3000, 2000)]) });
    expect(m.spending_power).toEqual(local("EUR").spending_power);
    expect(m.chargeback_risk).toMatchObject({ pct: 50, label: "Medium", paid_cents: 4000, reversed_cents: 2000 });
  });

  const cellParts: Record<string, FanInsightsPart> = { s02: part(6000, true, 14, 6000), s03: part(8000, true, 14, 8500, 500) };
  const route = (down?: string) => ((path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return Promise.resolve(MAP);
    if (ctx?.cellId === down) return Promise.reject(new TypeError("Failed to fetch"));
    return Promise.resolve(path.includes("total=") ? { above: ctx?.cellId === "s02" ? 4 : 6 } : cellParts[ctx!.cellId!]);
  }) as typeof relay.get;

  it("Cell mode: one ask per Cell, then one rank ask per Cell for the merged total", async () => {
    cellsOn(true);
    const get = vi.spyOn(relay, "get").mockImplementation(route());
    const out = await readFanInsightsCells(1001, "USD");
    expect(get.mock.calls.map(([p, c]) => `${p}@${(c as { cellId?: string } | undefined)?.cellId ?? ""}`)).toEqual([
      "/auth/cells@", "/admin/fan-insights/1001?currency=USD@s02", "/admin/fan-insights/1001?currency=USD@s03",
      "/admin/fan-insights/1001?currency=USD&total=14000@s02", "/admin/fan-insights/1001?currency=USD&total=14000@s03",
    ]);
    expect(get.mock.calls.slice(1).every(([, c]) => (c as { priority?: string }).priority === "background")).toBe(true);
    expect(out).toEqual({ sum: sumFanInsightParts(Object.values(cellParts)), above: 10 });
  });

  it("Cell mode: both rounds ask for the fan's own platform", async () => {
    cellsOn(true);
    const get = vi.spyOn(relay, "get").mockImplementation(route());
    await readFanInsightsCells(1001, "USD", "fansly");
    expect(get.mock.calls.slice(1).map(([p]) => p)).toEqual([
      ...Array(2).fill("/admin/fan-insights/1001?currency=USD&platform=fansly"),
      ...Array(2).fill("/admin/fan-insights/1001?currency=USD&platform=fansly&total=14000"),
    ]);
  });

  it.each([
    ["round 1", (p: string) => !p.includes("total=")],
    ["round 2", (p: string) => p.includes("total=")],
  ])("every Cell down in %s: no throw, every Cell named", async (_n, fails) => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) =>
      path !== "/auth/cells" && fails(path) ? Promise.reject(new TypeError("Failed to fetch")) : route()(path, ctx)) as typeof relay.get);
    await expect(readFanInsightsCells(1001, "USD")).resolves.toEqual({ failedCells: ["s02", "s03"] });
  });

  it.each([
    ["500", 500, ""], ["403 cell_scope_closed", 403, ""], ["503 grant age", 503, ""], ["401 actor_stale in round 2", 401, "total="],
  ])("a Cell %s flags that Cell instead of throwing", async (_n, status, round) => {
    cellsOn(true);
    vi.spyOn(relay, "get").mockImplementation(((path: string, ctx?: { cellId?: string }) =>
      path !== "/auth/cells" && ctx?.cellId === "s03" && path.includes(round) ? Promise.reject(new RelayError(status, null))
        : route()(path, ctx)) as typeof relay.get);
    await expect(readFanInsightsCells(1001, "USD")).resolves.toEqual({ failedCells: ["s03"] });
  });

  it("one Cell down: no throw, no rank ask, the failed Cell is named", async () => {
    cellsOn(true);
    const get = vi.spyOn(relay, "get").mockImplementation(route("s03"));
    await expect(readFanInsightsCells(1001, "USD")).resolves.toEqual({ failedCells: ["s03"] });
    expect(get.mock.calls.some(([p]) => (p as string).includes("total="))).toBe(false);
  });
});
