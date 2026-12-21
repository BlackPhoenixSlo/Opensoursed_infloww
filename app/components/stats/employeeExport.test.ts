import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/saveFile", () => ({ saveBlob: vi.fn() }));

import { employeeExport, type StatColumn } from "@/components/stats/employeeExport";
import type { ChattingStatsRow } from "@/hooks/useStats";
import { relay } from "@/lib/relay";
import { exportSections } from "@/lib/reportExport";
import { saveBlob } from "@/lib/saveFile";

const FROM = "2026-09-15T04:00:00.000Z";
const TO = "2026-10-15T03:59:59.999Z";

const ROW = {
  employee_id: 1, display_name: "Alpha One", per_account: [{ account_id: "11", account_nickname: "Creator Eleven" }],
  sales_cents: 150000, clocked_minutes: 480, sales_per_clocked_hour_cents: 15000, messages_per_clocked_hour: 50,
} as ChattingStatsRow;

const COLUMNS: StatColumn[] = [
  { key: "sales_cents", label: "Sales" }, { key: "clocked_minutes", label: "Clocked hours" },
  { key: "sales_per_clocked_hour_cents", label: "Sales per clocked hour" },
  { key: "messages_per_clocked_hour", label: "Messages sent per clocked hour" },
];

const POINT = { sales_cents: 100, direct_messages_sent: 1, direct_ppvs_sent: 0, ppvs_unlocked: 0, fans_chatted: 1 };
let dayFailed: string[] | undefined;
let creatorFailed: string[] | undefined;

beforeEach(() => {
  dayFailed = ["s03"];
  creatorFailed = ["s04"];
  vi.mocked(saveBlob).mockReset();
  vi.spyOn(relay, "get").mockImplementation((async (path: string) => {
    if (path.startsWith("/admin/stats/chatting-stats")) {
      return { bucket: "day", series: [{ ...POINT, start: "2026-09-15T00:00" }], by_employee: { "1": [POINT] },
        attribution_fallback: null, ...(dayFailed ? { failedCells: dayFailed } : {}) };
    }
    return { attribution_fallback: null, employees: [{ employee_id: 1, display_name: "Alpha One", per_account: [
      { account_id: "11", account_nickname: "Creator Eleven", messages_sent: 4, ppv_conversions: 1, revenue_cents: 100,
        revenue_by_kind: { ppv: 100, tip: 0 } }] }], ...(creatorFailed ? { failedCells: creatorFailed } : {}) };
  }) as typeof relay.get);
});
afterEach(() => vi.restoreAllMocks());

async function exported(rows: ChattingStatsRow[], partial: Parameters<typeof employeeExport>[0]["partial"],
  displays: ("total" | "day" | "creator")[]) {
  const build = employeeExport({ rows, columns: COLUMNS, from: FROM, to: TO, chatterOnly: false, partial });
  await exportSections("employee-reports", "Employee reports", await build({ displays, allFields: false, net: false, format: "csv" }), "csv");
  const [name, blob] = vi.mocked(saveBlob).mock.calls.at(-1)!;
  return { name, lines: (await blob.text()).split("\n") };
}

describe("employeeExport on partial data", () => {
  it("exports instead of refusing; the filename, the first row and every section name the missing Cells", async () => {
    const { name, lines } = await exported([ROW], { failedCells: ["s03"], clockedState: "ratesPartial" }, ["total", "day", "creator"]);
    expect(name).toBe("employee-reports_partial-data_s03-s04-unavailable.csv");
    expect(lines[0]).toBe('"Partial data · s03, s04 unavailable"');
    const after = (title: string) => lines[lines.indexOf(title) + 1];
    expect(after("Total")).toBe("Partial data · s03 unavailable");
    expect(after("By day")).toBe("Partial data · s03 unavailable");
    expect(after("By creator")).toBe('"Partial data · s03, s04 unavailable"');
  });

  it("a rate from partial sales carries the label on its column; clocked hours from a whole Control do not", async () => {
    const { lines } = await exported([ROW], { failedCells: ["s03"], clockedState: "ratesPartial" }, ["total"]);
    expect(lines[0]).toBe("Partial data · s03 unavailable");
    expect(lines[1]).toBe("Employee,Creators,Sales,Clocked hours,Sales per clocked hour (Partial data · s03 unavailable),"
      + "Messages sent per clocked hour (Partial data · s03 unavailable)");
    expect(lines[2]).toBe("Alpha One,Creator Eleven,1500,8,150,50");
  });

  it("Control missing: the clocked columns stay, blank and labelled, never 0", async () => {
    const blank = { ...ROW, clocked_minutes: null, sales_per_clocked_hour_cents: null, messages_per_clocked_hour: null };
    const { lines } = await exported([blank], { failedCells: ["s01"], clockedState: "missing" }, ["total"]);
    expect(lines[1]).toBe("Employee,Creators,Sales,Clocked hours (Partial data · s01 unavailable),"
      + "Sales per clocked hour (Partial data · s01 unavailable),Messages sent per clocked hour (Partial data · s01 unavailable)");
    expect(lines[2]).toBe("Alpha One,Creator Eleven,1500,,,");
  });

  it("a partial roster labels the breakdowns too, even when their own reads answer whole", async () => {
    dayFailed = undefined;
    creatorFailed = undefined;
    const { lines } = await exported([ROW], { failedCells: ["s03"] }, ["total", "day", "creator"]);
    const after = (title: string) => lines[lines.indexOf(title) + 1];
    expect(after("By day")).toBe("Partial data · s03 unavailable");
    expect(after("By creator")).toBe("Partial data · s03 unavailable");
  });

  it("a Creator without a model name never shows its account number", async () => {
    const bare = { ...ROW, per_account: [{ account_id: "11", account_nickname: null }] };
    vi.mocked(relay.get).mockResolvedValueOnce({ attribution_fallback: null, employees: [{ employee_id: 1,
      display_name: "Alpha One", per_account: [{ account_id: "11", account_nickname: null, messages_sent: 4,
        ppv_conversions: 1, revenue_cents: 100, revenue_by_kind: { ppv: 100, tip: 0 } }] }] });
    const { lines } = await exported([bare], undefined, ["total", "creator"]);
    expect(lines[2]).toBe("Alpha One,Unnamed Creator,1500,8,150,50");
    expect(lines[lines.indexOf("By creator") + 2]).toBe("Alpha One,Unnamed Creator,1,1,0,4,1");
    expect(lines.join("\n")).not.toMatch(/(^|,)11(,|$)/m);
  });

  it("a complete export keeps its plain name and no label row", async () => {
    dayFailed = undefined;
    creatorFailed = undefined;
    const { name, lines } = await exported([ROW], undefined, ["total", "day", "creator"]);
    expect(name).toBe("employee-reports.csv");
    expect(lines[0]).toBe("Total");
    expect(lines.some((l) => l.startsWith("Partial data"))).toBe(false);
  });
});
