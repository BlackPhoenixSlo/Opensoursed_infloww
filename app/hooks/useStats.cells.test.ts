import { afterEach, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { postBatchAttribute } from "./useStats";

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

it("Clock-event reassign in cell mode: window from Control, one write per Creator on its Cell, per-Cell result", async () => {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  const posts: { account: string | null; body: Record<string, unknown> }[] = [];
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    if (url.includes("/auth/cells")) return json(200, MAP);
    if (url.includes("/admin/shifts/clock-events/10/sales-window")) return json(200, WINDOW);
    const body = JSON.parse(String(init?.body));
    const account = new Headers(init?.headers).get("X-Account-Id");
    posts.push({ account, body });
    if (account === "a3") return json(502, { detail: "cell down" });
    return json(200, { updated: account === "a1" ? 2 : 1, attributed_employee_id: 9, tx_ids: account === "a1" ? [1, 2] : [1], skipped_split: 0 });
  });
  vi.stubGlobal("fetch", fetch);
  const r = await postBatchAttribute({ employeeId: 9, clockEventId: 10 });
  expect(posts.map((p) => p.account).sort()).toEqual(["a1", "a2", "a3"]);
  expect(posts.find((p) => p.account === "a3")!.body).toEqual({
    employee_id: 9, account_id: "a3", clock_window: { employee_id: 7, spans: [WINDOW.spans[2]], clock: WINDOW.clock },
  });
  expect(r.updated).toBe(3);
  expect(r.cells).toEqual([
    { cell: null, accountId: "missing", ok: false, reason: "Creator missing from the Cell map" },
    { cell: "s02", accountId: "a1", ok: true, updated: 2 },
    { cell: "s03", accountId: "a2", ok: true, updated: 1 },
    { cell: "s03", accountId: "a3", ok: false, reason: "Cell did not answer, move unconfirmed" },
  ]);
});
