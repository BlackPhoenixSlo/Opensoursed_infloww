import { describe, expect, it } from "vitest";

import {
  floorDiv, mergeChattingSeries, mergeChattingStats, mergeProxies, mergeCoverage, mergeIngestHealth, mergeRecent, mergeSalesAttr, newestLiveRev,
  pyRound2, pyRoundInt,
} from "./cellMerges";
import { keepFullAi, mergeRosterCounts } from "./rosterMerge";
import VECTORS from "./cellMerges.vectors.json";
import type { RosterCountsResp } from "@/hooks/useRosterCounts";
import type { ChattingSeriesResp, ChattingStatsResp, SaleNeedingAttribution, UnattributedRecentRow } from "@/hooks/useStats";
import type { Subtotal } from "@/lib/format";
import type { PoolSlot, ProxyHealth, ProxyMeta } from "@/lib/relayTypes";

const ROUND2: [number, number][] = [[8.345, 8.35], [1.005, 1.0], [2.675, 2.67], [0.125, 0.12], [0.375, 0.38], [0.625, 0.62],
  [0.875, 0.88], [3.125, 3.12], [15.625, 15.62], [233.33333333333334, 233.33], [0.005, 0.01], [0.015, 0.01], [0.025, 0.03],
  [0.035, 0.04], [1.115, 1.11], [10.005, 10.01], [0.145, 0.14], [1.255, 1.25], [100.0, 100.0], [0.0, 0.0], [1e-09, 0.0],
  [99.995, 100.0], [4.445, 4.45], [5.015, 5.01]];
const ROUND0: [number, number][] = [[0.5, 0], [1.5, 2], [2.5, 2], [3.5, 4], [2.4999999999999996, 2], [2.5000000000000004, 3],
  [2.3333333333333335, 2], [0.0, 0], [1000000.5, 1000000]];
const FLOORDIV: [number, number, number][] = [[7, 2, 3], [-7, 2, -4], [540120, 480, 1125], [0, 3, 0],
  [1000000000000001, 7, 142857142857143]];

describe("Python rounding", () => {
  it.each(ROUND2)("round(%s, 2) = %s", (x, want) => expect(pyRound2(x)).toBe(want));
  it.each(ROUND0)("round(%s) = %s", (x, want) => expect(pyRoundInt(x)).toBe(want));
  it.each(FLOORDIV)("%s // %s = %s", (a, b, want) => expect(floorDiv(a, b)).toBe(want));
});

const sortAccounts = (r: ChattingStatsResp) => ({
  ...r, employees: r.employees.map((e) => ({ ...e, per_account: [...e.per_account].sort((a, b) => a.account_id.localeCompare(b.account_id)) })),
});
const minutesOf = (r: ChattingStatsResp) => Object.fromEntries(r.employees.map((e) => [String(e.employee_id), e.clocked_minutes!]));

describe("mergeChattingStats equals the single-relay answer (vectors from service/stats_employees.py)", () => {
  it.each(["owner", "chatter"] as const)("%s session", (who) => {
    const { parts, single } = VECTORS.chatting[who] as unknown as { parts: ChattingStatsResp[]; single: ChattingStatsResp };
    expect(sortAccounts(mergeChattingStats(parts, who === "owner" ? minutesOf(single) : null))).toEqual(sortAccounts(single));
  });

  it("one Cell is the Cell's answer without the raw fields", () => {
    const part = VECTORS.chatting.owner.parts[0] as unknown as ChattingStatsResp;
    const shown = Object.fromEntries(Object.entries(part.employees[0]).filter(([k]) => k !== "chat_tip_cents" && k !== "reply_seconds"));
    expect(Object.keys(part.employees[0])).toContain("chat_tip_cents");
    expect(mergeChattingStats([part], minutesOf(part)).employees[0]).toEqual(shown);
  });

  it("row and report subtotals sum per currency; absent stays absent", () => {
    const part = VECTORS.chatting.owner.parts[0] as unknown as ChattingStatsResp;
    const row = part.employees[0];
    const usd = (c: number) => ({ currency: "USD", cents: c });
    const out = mergeChattingStats([
      { ...part, employees: [{ ...row, subtotals: [usd(1), { currency: "BRL", cents: 1050 }] }], subtotals: [usd(1)] },
      { ...part, employees: [{ ...row, subtotals: [usd(2)] }], subtotals: [usd(2), { currency: "CLP", cents: 1234 }] },
    ], null);
    expect(out.employees[0].subtotals).toEqual([usd(3), { currency: "BRL", cents: 1050 }]);
    expect(out.subtotals).toEqual([usd(3), { currency: "CLP", cents: 1234 }]);
    expect(mergeChattingStats([part], null)).not.toHaveProperty("subtotals");
  });

  it.each([
    ["USD Cell + EUR Cell: CVR over the USD Creators' fans, no $/hour against mixed time", 6, [{ currency: "EUR", cents: 5000 }], 50, null],
    ["two USD Cells: CVR and $/hour over everything", 6, [], 20, 1000],
    ["older relays without usd_fans_chatted: fans_chatted stands in", undefined, [], 20, 1000],
  ] as const)("%s", (_n, eurUsdFans, eurSubs, cvr, perHour) => {
    const part = VECTORS.chatting.owner.parts[0] as unknown as ChattingStatsResp;
    const row = { ...part.employees[0], fans_chatted: 4, fans_who_spent: 2, direct_message_sales_cents: 1000, chat_tip_cents: 0,
      clocked_minutes: 60, usd_fans_chatted: 4, subtotals: [{ currency: "USD", cents: 1000 }] };
    const other = { ...row, fans_chatted: 6, fans_who_spent: 0, direct_message_sales_cents: 0, usd_fans_chatted: eurSubs.length ? 0 : eurUsdFans,
      subtotals: [{ currency: "USD", cents: 0 }, ...eurSubs] };
    const [out] = mergeChattingStats([{ ...part, employees: [row] }, { ...part, employees: [other] }],
      { [String(row.employee_id)]: 60 }).employees;
    expect([out.fan_cvr, out.sales_per_clocked_hour_cents, "usd_fans_chatted" in out]).toEqual([cvr, perHour, false]);
  });

  const CLOCKED_KEYS = ["clocked_minutes", "sales_per_clocked_hour_cents", "messages_per_clocked_hour", "fans_chatted_per_clocked_hour"] as const;
  const dataCellParts = (who: "owner" | "chatter") => (VECTORS.chatting[who].parts as unknown as ChattingStatsResp[]).map((p) => ({
    ...p, employees: p.employees.map((e) => ({ ...e, ...Object.fromEntries(CLOCKED_KEYS.map((k) => [k, null])) })),
  }));

  it("Data Cell sales + Control clocked minutes equal the single-box answer", () => {
    const single = VECTORS.chatting.owner.single as unknown as ChattingStatsResp;
    const clocked = minutesOf(single);
    expect(sortAccounts(mergeChattingStats(dataCellParts("owner"), clocked))).toEqual(sortAccounts(single));
    const row9 = mergeChattingStats(dataCellParts("owner"), clocked).employees.find((e) => e.employee_id === 9)!;
    expect(row9.sales_per_clocked_hour_cents).toBe(floorDiv((12000 + 345) * 60, 480));
  });

  it("a chatter's Control answer (null) keeps every clocked field null, as the single box", () => {
    const { single } = VECTORS.chatting.chatter as unknown as { single: ChattingStatsResp };
    expect(sortAccounts(mergeChattingStats(dataCellParts("chatter"), null))).toEqual(sortAccounts(single));
  });

  it("an Employee Control has no clock time for: 0 minutes, no rates, never a full-looking rate", () => {
    const [row] = mergeChattingStats(dataCellParts("owner"), {}).employees;
    expect(CLOCKED_KEYS.map((k) => row[k])).toEqual([0, null, null, null]);
  });

  it("Control down: rows kept, every clocked field null", () => {
    const out = mergeChattingStats(dataCellParts("owner"), null);
    expect(out.employees.map((e) => e.employee_id).sort()).toEqual([5, 7, 9]);
    expect(out.employees.every((e) => CLOCKED_KEYS.every((k) => e[k] === null))).toBe(true);
  });

  it("two clean Cells mixed together: no $/clocked-hour against Control minutes", () => {
    const part = dataCellParts("owner")[0];
    const row = { ...part.employees[0], direct_message_sales_cents: 1000, chat_tip_cents: 0, subtotals: [{ currency: "USD", cents: 1000 }] };
    const eur = { ...row, direct_message_sales_cents: 0, subtotals: [{ currency: "EUR", cents: 5000 }] };
    const clocked = { [String(row.employee_id)]: 60 };
    expect(mergeChattingStats([{ ...part, employees: [row] }, { ...part, employees: [eur] }], clocked).employees[0])
      .toMatchObject({ clocked_minutes: 60, sales_per_clocked_hour_cents: null });
    expect(mergeChattingStats([{ ...part, employees: [row] }], clocked).employees[0].sales_per_clocked_hour_cents).toBe(1000);
  });

  it("chatter_ids and attribution_fallback come from any Cell", () => {
    const empty = { employees: [], attribution_fallback: null, chatter_ids: null };
    expect(mergeChattingStats([empty, { ...empty, attribution_fallback: "fb", chatter_ids: [3, 4] }], null))
      .toEqual({ employees: [], attribution_fallback: "fb", chatter_ids: [3, 4] });
  });
});

describe("mergeChattingSeries", () => {
  it("equals the single-relay series, DST repeat hour kept apart", () => {
    const { parts, single } = VECTORS.series as unknown as { parts: ChattingSeriesResp[]; single: ChattingSeriesResp };
    expect(mergeChattingSeries(parts, "hour")).toEqual(single);
  });
  it.each<[string, (Subtotal[] | undefined)[], Subtotal[] | undefined]>([
    ["$100 + €80 across Cells: both subtotals kept", [[{ currency: "USD", cents: 10000 }], [{ currency: "EUR", cents: 8000 }]],
      [{ currency: "USD", cents: 10000 }, { currency: "EUR", cents: 8000 }]],
    ["same currency adds", [[{ currency: "EUR", cents: 1 }], [{ currency: "EUR", cents: 2 }]], [{ currency: "EUR", cents: 3 }]],
    ["older Cells without subtotals: none", [undefined, undefined], undefined],
  ])("%s", (_n, subs, want) => {
    const part = (s?: Subtotal[]) => ({ bucket: "day", series: [{ start: "2026-09-15T00:00", sales_cents: s?.[0]?.currency === "USD" ? 10000 : 0,
      direct_messages_sent: 0, direct_ppvs_sent: 0, ppvs_unlocked: 0, fans_chatted: 0 }], by_employee: {}, attribution_fallback: null,
      ...(s && { subtotals: s }) }) as ChattingSeriesResp;
    expect(mergeChattingSeries(subs.map(part), "day").subtotals).toEqual(want);
  });
  it("no Cells: empty series of the asked bucket", () => {
    expect(mergeChattingSeries([], "day")).toEqual({ bucket: "day", series: [], by_employee: {}, attribution_fallback: null });
  });
});

describe("mergeRosterCounts", () => {
  it.each<[string, RosterCountsResp[], RosterCountsResp]>([
    ["no Cells", [], { counts: {} }],
    ["counts union, now is the newest", [{ counts: { "10": { unread: 1, owe_reply: 0 } }, now: 5 },
      { counts: { "20": { unread: 0, owe_reply: 2 } }, now: 9 }],
    { counts: { "10": { unread: 1, owe_reply: 0 }, "20": { unread: 0, owe_reply: 2 } }, now: 9 }],
    ["a short Creator stays short beside another Cell's", [{ counts: { "10": { unread: 1, owe_reply: 0, tabs_short: true } } },
      { counts: { "20": { unread: 0, owe_reply: 2 } } }],
    { counts: { "10": { unread: 1, owe_reply: 0, tabs_short: true }, "20": { unread: 0, owe_reply: 2 } } }],
    ["watch union; a Cell without it adds nothing", [{ counts: {}, watch: { "10": { state: "none", waiting_since: 3 } } },
      { counts: {} }, { counts: {}, watch: { "20": { state: "open", no_chatter: true } } }],
    { counts: {}, watch: { "10": { state: "none", waiting_since: 3 }, "20": { state: "open", no_chatter: true } } }],
    ["the Cell that counted a Creator owns its watch; a later bare answer never wipes it",
      [{ counts: { "10": { unread: 1, owe_reply: 0 } }, watch: { "10": { state: "none", waiting_since: 3, no_chatter: true } } },
        { counts: {}, watch: { "10": { state: "none" } } }],
      { counts: { "10": { unread: 1, owe_reply: 0 } }, watch: { "10": { state: "none", waiting_since: 3, no_chatter: true } } }],
  ])("%s", (_n, parts, want) => expect(mergeRosterCounts(parts)).toEqual(want));
});

describe("keepFullAi", () => {
  it.each<[string, { cell: string; full_ai?: string[] }[], Record<string, string[]> | undefined, Record<string, string[]>, string[] | undefined]>([
    ["union sorted across Cells; a silent Cell with nothing kept adds nothing",
      [{ cell: "s01", full_ai: ["20"] }, { cell: "s02" }, { cell: "s03", full_ai: ["10", "20"] }], undefined,
      { s01: ["20"], s03: ["10", "20"] }, ["10", "20"]],
    ["told empty stays an empty list", [{ cell: "s01", full_ai: [] }, { cell: "s02" }], undefined, { s01: [] }, []],
    ["a Cell drops an id while another Cell is late: the id is gone",
      [{ cell: "s02", full_ai: ["c"] }, { cell: "s03" }], { s02: ["a"], s03: ["b"] }, { s02: ["c"], s03: ["b"] }, ["b", "c"]],
    ["a missing Cell keeps its own last ids", [{ cell: "s02", full_ai: [] }, { cell: "s03" }], { s02: ["a"], s03: ["b"] },
      { s02: [], s03: ["b"] }, ["b"]],
    ["an old-version Cell without the key keeps its last", [{ cell: "s02", full_ai: ["a"] }, { cell: "s03" }], { s03: ["b"] },
      { s02: ["a"], s03: ["b"] }, ["a", "b"]],
    ["a Cell with nothing kept contributes nothing", [{ cell: "s02", full_ai: ["a"] }, { cell: "s03" }], undefined,
      { s02: ["a"] }, ["a"]],
    ["a Cell gone from the map is dropped", [{ cell: "s02", full_ai: ["a"] }], { s02: ["a"], s09: ["z"] }, { s02: ["a"] }, ["a"]],
    ["single box missing key keeps the last", [{ cell: "" }], { "": ["a"] }, { "": ["a"] }, ["a"]],
    ["single box [] clears", [{ cell: "", full_ai: [] }], { "": ["a"] }, { "": [] }, []],
    ["nothing known yet: unknown", [{ cell: "" }], undefined, {}, undefined],
  ])("%s", (_n, reads, last, byCell, fullAi) => expect(keepFullAi(reads, last)).toEqual(
    fullAi ? { byCell, full_ai: fullAi } : { byCell }));
});

describe("newestLiveRev", () => {
  it.each([
    ["no Cells", [], { live_rev: null }],
    ["whole answer of the newest fetch, never mixed", [
      { live_rev: "202611300900-b", live_fetched_at: 10, sign_rules: "s02" },
      { live_rev: "202611010900-a", live_fetched_at: 20, sign_rules: "s03" },
      { live_rev: null, live_fetched_at: null }],
    { live_rev: "202611010900-a", live_fetched_at: 20, sign_rules: "s03" }],
  ])("%s", (_n, parts, want) => expect(newestLiveRev(parts)).toEqual(want));
});

describe("mergeCoverage / mergeIngestHealth", () => {
  const cov = (id: string, out: number, att: number, auto = false) => ({ from: "2026-11-01", to: null, automation_employee_present: auto,
    per_account: [{ account_id: id, display_name: null, outbound_total: out, attributed_count: att, attributed_to_human: att,
      attributed_to_automation: 0, unattributed_count: out - att, coverage_pct: 0 }], totals: { outbound_total: out, coverage_pct: 0 } });
  it("coverage re-weights the total from the summed counts", () => {
    const out = mergeCoverage([cov("1", 3, 1), cov("2", 1, 1, true)]);
    expect(out.totals).toEqual({ outbound_total: 4, coverage_pct: 50 });
    expect(out.per_account.map((r) => r.account_id)).toEqual(["1", "2"]);
    expect(out.automation_employee_present).toBe(true);
    expect(() => mergeCoverage([])).toThrow("no Cell answered");
  });
  it("coverage rounds exact midpoints as Python does", () => {
    expect(mergeCoverage([cov("1", 16, 1)]).totals.coverage_pct).toBe(6.2);
  });
  it("ingest health with no answers is unavailable", () => {
    expect(() => mergeIngestHealth([])).toThrow("no Cell answered");
  });
  it("ingest health takes the worst tier and the newest as_of", () => {
    const h = (t: "green" | "yellow" | "red", at: string) => ({ overall_status: t, as_of: at, accounts: [] });
    const out = mergeIngestHealth([h("yellow", "2026-11-30T10:00:00"), h("red", "2026-11-30T09:00:00"), h("green", "2026-11-30T11:00:00")]);
    expect([out.overall_status, out.as_of]).toEqual(["red", "2026-11-30T11:00:00"]);
  });
});

describe("mergeSalesAttr", () => {
  const row = (id: number, occurred_at: string | null): SaleNeedingAttribution => ({
    id, account_id: String(id), fan_id: null, kind: "ppv", status: "cleared", amount_cents: 100, currency: "USD", occurred_at,
    description: null, attributed_employee_id: null, attributed_employee_name: null, candidate_chatters: [] });
  it("newest first across Cells, cut to the limit, undated last", () => {
    const out = mergeSalesAttr([{ rows: [row(1, "2026-11-03T10:00:00"), row(2, null)] },
      { rows: [row(3, "2026-11-04T00:00:00"), row(4, "2026-11-01T00:00:00")] }], 3);
    expect(out.rows.map((r) => r.id)).toEqual([3, 1, 4]);
  });
});

describe("mergeRecent", () => {
  const row = (account_id: string, created_at: string | null): UnattributedRecentRow =>
    ({ account_id, fan_id: null, message_id: null, created_at, body: "", media_count: 0 });
  it("newest first across Cells, cut to the limit, undated last", () => {
    const out = mergeRecent([
      { messages: [row("10", "2026-11-03T10:00:00"), row("10", null)] },
      { messages: [row("20", "2026-11-03T10:00:00.500000"), row("20", "2026-11-01T00:00:00")] },
    ], 3);
    expect(out.messages.map((m) => [m.account_id, m.created_at])).toEqual([
      ["20", "2026-11-03T10:00:00.500000"], ["10", "2026-11-03T10:00:00"], ["20", "2026-11-01T00:00:00"]]);
  });
});

describe("mergeProxies", () => {
  const health = (state: ProxyHealth["state"]): ProxyHealth => ({ state, errors: state === "healthy" ? 0 : 1 });
  const proxy = (label: string, ids: string[], state: ProxyHealth["state"]): ProxyMeta => ({
    label, scheme: "http", host: "h", port: 1, health: health(state),
    assigned_accounts: ids.map((id) => ({ id, nickname: `N${id}`, color: null })), assigned_account_ids: ids,
    assigned_account: ids[0] ? { id: ids[0], nickname: `N${ids[0]}`, color: null } as ProxyMeta["assigned_account"] : null,
    assigned_account_id: ids[0] ?? null,
  });
  const slot = (n: number, state: ProxyHealth["state"], cell?: string, ids: string[] = []): PoolSlot => ({
    slot: n, ...(cell ? { cell } : {}), health: { state, down: state === "bad" || state === "rechecking" },
    ttfb_ms: 100 + n, creators: ids.length, account_ids: ids,
  });
  it("keeps proxy rows, every Cell's pool slots, and accounts", () => {
    const s02 = {
      proxies: [proxy("p1", [], "healthy"), proxy("p2", ["10"], "suspect")],
      pool: { size: 2, account_ids: ["11"], bad: 0, proxies: [slot(1, "healthy")] },
      accounts: [{ id: "10" }, { id: "11" }],
    };
    const s03 = {
      proxies: [proxy("p1", ["20"], "bad"), proxy("p2", ["21"], "healthy")],
      pool: { size: 2, account_ids: ["22", "11"], bad: 1, proxies: [slot(2, "rechecking"), slot(1, "bad")] },
      accounts: [{ id: "20" }, { id: "21" }, { id: "22" }],
    };
    expect(mergeProxies([s02, s03])).toEqual({
      proxies: [...s02.proxies, ...s03.proxies],
      pool: { size: 2, account_ids: ["11", "22"], bad: 1, proxies: [slot(1, "healthy"), slot(1, "bad"), slot(2, "rechecking")] },
      accounts: [{ id: "10" }, { id: "11" }, { id: "20" }, { id: "21" }, { id: "22" }],
    });
  });
  it.each([
    ["same slot on two Cells keeps both rows", [[slot(1, "healthy", "s02", ["10"])], [slot(1, "bad", "s03", ["20", "21"])]],
      [slot(1, "healthy", "s02", ["10"]), slot(1, "bad", "s03", ["20", "21"])]],
    ["rows sort by Cell then slot", [[slot(2, "healthy", "s03"), slot(1, "healthy", "s03")], [slot(3, "suspect", "s02")]],
      [slot(3, "suspect", "s02"), slot(1, "healthy", "s03"), slot(2, "healthy", "s03")]],
  ] as const)("%s", (_name, cells, rows) => {
    const out = mergeProxies(cells.map((proxies) => ({ proxies: [], pool: { size: 3, account_ids: [], bad: 1, proxies: [...proxies] } })));
    expect(out.pool).toEqual({ size: 3, account_ids: [], bad: 1, proxies: rows });
  });
  it("retains the Cell and endpoint of each colliding proxy label", () => {
    const a = { ...proxy("p", ["10"], "healthy"), cell: "s02" };
    const b = { ...proxy("p", ["20"], "bad"), cell: "s03", host: "other" };
    expect(mergeProxies([{ proxies: [a] }, { proxies: [b] }]).proxies).toEqual([a, b]);
  });
  it("a list without pool or accounts keeps them absent", () => {
    expect(mergeProxies([{ proxies: [] }, { proxies: [] }])).toEqual({ proxies: [] });
  });
});
