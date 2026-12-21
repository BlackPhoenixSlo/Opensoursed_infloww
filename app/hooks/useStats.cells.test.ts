import { afterEach, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { INITIAL_RECORD, recordReducer, recordText } from "@/components/shifts/shiftRecordRow";
import { postBatchAttribute } from "@/lib/batchAttribute";
import { readChattingStats } from "./useStats";

const MAP = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [
    { platform: "onlyfans", account_id: "a1", cell: "s02" }, { platform: "onlyfans", account_id: "a2", cell: "s03" },
    { platform: "onlyfans", account_id: "a3", cell: "s03" },
  ],
};
const WINDOW = {
  clock_event_id: 10, employee_id: 7,
  clock: [{ account_id: "a3", employee_id: 8, from: "2026-12-01T09:30:00Z", to: "2026-12-01T10:00:00Z" }],
  spans: [
    { account_id: "a1", from: "2026-12-01T09:00:00Z", to: "2026-12-01T10:00:00Z" },
    { account_id: "a2", from: "2026-12-01T09:00:00Z", to: "2026-12-01T10:00:00Z" },
    { account_id: "a3", from: "2026-12-01T09:30:00Z", to: "2026-12-01T10:00:00Z" },
    { account_id: "missing", from: "2026-12-01T09:00:00Z", to: "2026-12-01T10:00:00Z" },
  ],
};

afterEach(() => {
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  forgetCellMap();
  vi.unstubAllGlobals();
});

function attributeCells(answer: (account: string | null) => Response | "hang" | null = () => null) {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  const posts: { account: string | null; body: Record<string, unknown> }[] = [];
  const windowGets: string[] = [];
  const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("/auth/cells")) return json(200, MAP);
    if (url.includes("/admin/shifts/clock-events/10/sales-window")) {
      windowGets.push(url);
      return json(200, WINDOW);
    }
    const body = JSON.parse(String(init?.body));
    const account = new Headers(init?.headers).get("X-Account-Id");
    posts.push({ account, body });
    const reply = answer(account);
    if (reply === "hang") {
      return new Promise<Response>((_, reject) => init?.signal?.addEventListener("abort", () => reject(init.signal!.reason), { once: true }));
    }
    const n = Array.isArray(body.tx_ids) ? body.tx_ids.length : account === "a1" ? 2 : 1;
    return reply ?? json(200, { updated: n, attributed_employee_id: 9, tx_ids: Array.from({ length: n }, (_, i) => i + 1), skipped_split: 0 });
  }));
  return Object.assign(posts, { windowGets });
}

it("Clock-event reassign in cell mode: window from Control, one write per Creator on its Cell, per-Cell result", async () => {
  const posts = attributeCells((account) => (account === "a3" ? new Response("", { status: 502 }) : null));
  const r = await postBatchAttribute({ employeeId: 9, clockEventId: 10 });
  expect(posts.map((p) => p.account).sort()).toEqual(["a1", "a2", "a3"]);
  expect(posts.find((p) => p.account === "a3")!.body).toEqual({
    employee_id: 9, account_id: "a3", clock_window: { employee_id: 7, spans: [WINDOW.spans[2]], clock: WINDOW.clock },
  });
  expect(r.window).toEqual(WINDOW);
  expect(r.updated).toBe(3);
  expect(r.cells).toEqual([
    { cell: null, accountId: "missing", ok: false, unknown: false, reason: "Creator missing from the Cell map" },
    { cell: "s02", accountId: "a1", ok: true, updated: 2 },
    { cell: "s03", accountId: "a2", ok: true, updated: 1 },
    { cell: "s03", accountId: "a3", ok: false, unknown: true, reason: "Cell did not answer, the move may have applied" },
  ]);
});

it("Clock-event retry keeps the first window, re-posts only the failed Creators", async () => {
  const posts = attributeCells();
  const r = await postBatchAttribute({ employeeId: 9, clockEventId: 10, retry: { window: WINDOW, accountIds: ["a3", "missing"] } });
  expect(posts.windowGets).toEqual([]);
  expect(posts.map((p) => [p.account, p.body.clock_window])).toEqual([["a3", { employee_id: 7, spans: [WINDOW.spans[2]], clock: WINDOW.clock }]]);
  expect(r.cells).toEqual([
    { cell: null, accountId: "missing", ok: false, unknown: false, reason: "Creator missing from the Cell map" },
    { cell: "s03", accountId: "a3", ok: true, updated: 1 },
  ]);
});

it("Clock-event retry: an asked Creator no longer in the window stays unconfirmed, never silently cleared", async () => {
  const posts = attributeCells();
  const narrowed = { ...WINDOW, spans: WINDOW.spans.filter((s) => s.account_id !== "a3") };
  const r = await postBatchAttribute({ employeeId: 9, clockEventId: 10, retry: { window: narrowed, accountIds: ["a3"] } });
  expect(posts.length).toBe(0);
  expect(r.cells).toEqual([
    { cell: null, accountId: "a3", ok: false, unknown: true, reason: "Creator left this shift's sales window, the move may have applied" },
  ]);
});

it("A Cell that never answers is cut at the write deadline and settles unconfirmed", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  try {
    attributeCells((account) => (account === "a2" ? "hang" : null));
    const pending = postBatchAttribute({ employeeId: 9, sales: [{ txId: 1, accountId: "a1" }, { txId: 2, accountId: "a2" }] });
    await vi.advanceTimersByTimeAsync(8_000);
    const r = await pending;
    expect(r.cells).toEqual([
      { cell: "s02", accountId: "a1", ok: true, updated: 1 },
      { cell: "s03", accountId: "a2", ok: false, unknown: true, reason: "Cell did not answer, the move may have applied" },
    ]);
  } finally {
    vi.useRealTimers();
  }
});

it("Sales batch in cell mode: a 500 Cell leaves the others applied and lists the failed Creator", async () => {
  const posts = attributeCells((account) => (account === "a2" ? new Response(JSON.stringify({ detail: "boom" }), { status: 500 }) : null));
  const r = await postBatchAttribute({ employeeId: 9, sales: [
    { txId: 1, accountId: "a1", attributed: 4 }, { txId: 2, accountId: "a1", attributed: null }, { txId: 1, accountId: "a2", attributed: 4 },
    { txId: 5, accountId: "a3" },
  ] });
  expect(posts.map((p) => [p.account, p.body.tx_ids, p.body.expect])).toEqual([
    ["a1", [1, 2], { 1: 4, 2: null }], ["a2", [1], { 1: 4 }], ["a3", [5], {}],
  ]);
  expect(r.updated).toBe(3);
  expect(r.cells).toEqual([
    { cell: "s02", accountId: "a1", ok: true, updated: 2 },
    { cell: "s03", accountId: "a2", ok: false, unknown: true, reason: "Cell error, the move may have applied" },
    { cell: "s03", accountId: "a3", ok: true, updated: 1 },
  ]);
});

const CHAT_ROW = {
  employee_id: 7, display_name: "E7", per_account: [{ account_id: "a1", account_nickname: null }], direct_messages_sent: 120,
  direct_ppvs_sent: 0, ppvs_unlocked: 0, character_count: 0, fans_chatted: 6, sales_cents: 1000, ppv_sales_cents: 0,
  tip_sales_cents: 0, direct_message_sales_cents: 1000, mass_message_sales_cents: 0, priority_mass_message_sales_cents: 0,
  fans_who_spent: 1, replies: 0, chat_tip_cents: 200, reply_seconds: 0, usd_fans_chatted: 6, golden_ratio: 0, unlock_rate: null,
  fan_cvr: 16.67, avg_spend_per_fan_cents: 1200, avg_reply_seconds: null, clocked_minutes: null,
  sales_per_clocked_hour_cents: null, messages_per_clocked_hour: null, fans_chatted_per_clocked_hour: null,
};

function chattingCells(answer: (cell: string, url: string) => Response, map: object = MAP) {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  const asked: [string, string][] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("/auth/cells")) return new Response(JSON.stringify(map), { status: 200, headers: { "content-type": "application/json" } });
    const cell = new Headers(init?.headers).get("X-Cell-Id") ?? "";
    asked.push([cell, url]);
    return answer(cell, url);
  }));
  return asked;
}
const ok = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const fault = () => new Response(JSON.stringify({ detail: "boom" }), { status: 500, headers: { "content-type": "application/json" } });
const PATH = "/admin/stats/chatting-stats?from=2026-11-01&to=2026-11-03";

it("Cell mode: Control's clocked minutes join the Data Cells' sales; $/clocked-hour as on one box", async () => {
  const asked = chattingCells((cell, url) => cell === "s01" ? ok({ clocked: { 7: 60 } })
    : ok({ employees: cell === "s02" ? [CHAT_ROW] : [], attribution_fallback: null, chatter_ids: null }));
  const r = await readChattingStats(PATH);
  expect(asked.find(([c]) => c === "s01")?.[1]).toContain("clocked_only=true");
  expect(r.failedCells).toBeUndefined();
  expect(r.clockedState).toBeUndefined();
  expect(r.employees[0]).toMatchObject({ clocked_minutes: 60, sales_per_clocked_hour_cents: 1200, messages_per_clocked_hour: 120,
    fans_chatted_per_clocked_hour: 6 });
});

it.each([500, 401, 403, 400])("Cell mode, Control answers %s: rows kept, clocked fields null, Control listed as missing", async (status) => {
  chattingCells((cell) => cell === "s01" ? new Response(JSON.stringify({ detail: "no" }), { status, headers: { "content-type": "application/json" } })
    : ok({ employees: cell === "s02" ? [CHAT_ROW] : [], attribution_fallback: null, chatter_ids: null }));
  const r = await readChattingStats(PATH);
  expect(r.failedCells).toEqual(["s01"]);
  expect(r.clockedState).toBe("missing");
  expect(r.employees).toHaveLength(1);
  expect(r.employees[0]).toMatchObject({ sales_cents: 1000, clocked_minutes: null, sales_per_clocked_hour_cents: null });
});

it("Cell mode, a Data Cell down: the clocked rates are marked partial, not only the page", async () => {
  chattingCells((cell) => cell === "s01" ? ok({ clocked: { 7: 60 } }) : cell === "s03" ? fault()
    : ok({ employees: [CHAT_ROW], attribution_fallback: null, chatter_ids: null }));
  const r = await readChattingStats(PATH);
  expect(r.failedCells).toEqual(["s03"]);
  expect(r.clockedState).toBe("ratesPartial");
  expect(r.employees[0].sales_per_clocked_hour_cents).toBe(1200);
});

it("Cell mode, the map names no Control: clocked fields null and Control listed as missing, never complete", async () => {
  const asked = chattingCells(() => ok({ employees: [CHAT_ROW], attribution_fallback: null, chatter_ids: null }),
    { ...MAP, control: null });
  const r = await readChattingStats(PATH);
  expect(asked.some(([, url]) => url.includes("clocked_only"))).toBe(false);
  expect(r.failedCells).toEqual(["Control"]);
  expect(r.clockedState).toBe("missing");
  expect(r.employees[0]).toMatchObject({ clocked_minutes: null, sales_per_clocked_hour_cents: null });
});

it("A Cell that finds a sale changed since the read reports it stale, never as moved", async () => {
  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  attributeCells((account) => (account === "a2"
    ? json({ updated: 0, attributed_employee_id: 9, tx_ids: [3], moved: [], already: [], superseded: [3], skipped_split: 0 })
    : null));
  const r = await postBatchAttribute({ employeeId: 9, sales: [{ txId: 1, accountId: "a1", attributed: 4 }, { txId: 3, accountId: "a2", attributed: 4 }] });
  expect(r.updated).toBe(1);
  expect(r.cells).toEqual([
    { cell: "s02", accountId: "a1", ok: true, updated: 1 },
    { cell: "s03", accountId: "a2", ok: false, unknown: false, stale: true, superseded: [3], updated: 0,
      reason: "1 sale changed since — refresh" },
  ]);
});

it("One box: a shift's reassign that moved one sale and lost one to a newer write shows both, per Creator", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
    updated: 1, attributed_employee_id: 9, tx_ids: [5, 6, 7], moved: [5], already: [7], superseded: [6], skipped_split: 0,
    tx_accounts: { 5: "a1", 6: "a1", 7: "a2" },
  }), { status: 200, headers: { "content-type": "application/json" } })));
  const result = await postBatchAttribute({ employeeId: 9, clockEventId: 10 });
  const state = recordReducer({ ...INITIAL_RECORD, mode: "reassign" }, { type: "reassigned", employeeId: 9, result, retry: false, shift: "k" });
  const names: Record<string, string> = { a1: "Ava", a2: "Bea" };
  expect(recordText(state, (id) => names[id])).toEqual({
    note: "Sales moved by Creator — Ava 1, Bea 0 (1 already assigned).", error: "Ava — not moved: 1 sale changed since — refresh.",
  });
});
