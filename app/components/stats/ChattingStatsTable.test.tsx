import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";

vi.mock("@/lib/appliedSettings", () => ({ useAppliedSettings: () => ({ data: undefined }) }));
let owner = false;
vi.mock("@/contexts/UserContext", () => ({
  useOptionalUser: () => (owner ? { user: { user_id: "owner-1", username: "owner" } } : { user: null }),
}));

import ChattingStatsTable, { chattingKpis } from "@/components/stats/ChattingStatsTable";
import type { TimesheetRow } from "@/lib/shifts";
import { type ChattingStatsRow } from "@/hooks/useStats";
import { fmtReplyTime } from "@/lib/format";

const FROM = "2026-09-15T04:00:00.000Z";
const TO = "2026-10-15T03:59:59.999Z";

const ROW: ChattingStatsRow = {
  employee_id: 1, display_name: "Alpha One",
  per_account: [{ account_id: "11", account_nickname: "Creator Eleven" }],
  sales_cents: 150000, ppv_sales_cents: 120000, tip_sales_cents: 30000, direct_message_sales_cents: 90000,
  mass_message_sales_cents: 45000, priority_mass_message_sales_cents: 7500, direct_messages_sent: 400, direct_ppvs_sent: 40, golden_ratio: 10,
  ppvs_unlocked: 10, unlock_rate: 25, fans_chatted: 80, fans_who_spent: 8, fan_cvr: 10, avg_spend_per_fan_cents: 15000,
  character_count: 12000, replies: 30, avg_reply_seconds: 185, clocked_minutes: 480, sales_per_clocked_hour_cents: 15000,
  messages_per_clocked_hour: 50, fans_chatted_per_clocked_hour: 10,
};
const IDLE: ChattingStatsRow = {
  ...ROW, employee_id: 2, display_name: "Beta Two",
  per_account: [{ account_id: "11", account_nickname: "Creator Eleven" }, { account_id: "12", account_nickname: null }],
  sales_cents: 0, direct_message_sales_cents: 0, mass_message_sales_cents: 0, golden_ratio: null,
  avg_reply_seconds: null, clocked_minutes: 0, sales_per_clocked_hour_cents: null,
  messages_per_clocked_hour: null, fans_chatted_per_clocked_hour: null,
};

const PRIOR_FROM = "2026-08-16T04:00:00.000Z";
const PRIOR_TO = "2026-09-15T03:59:59.999Z";

let fetchMock: ReturnType<typeof vi.fn>;
let employees: ChattingStatsRow[];
let priorEmployees: ChattingStatsRow[];

const SHEET = (employee_id: number, scheduled_minutes: number): TimesheetRow => ({
  key: String(employee_id), display_name: `E${employee_id}`, scheduled_shifts: 1, shifts_worked: 1, scheduled_minutes,
  worked_minutes: 0, recorded_earnings_cents: 0, open_now: false, employee_id, group_name: null,
});

beforeEach(() => {
  employees = [IDLE, ROW];
  priorEmployees = [];
  owner = false;
  fetchMock = vi.fn(async (url: string) => {
    if (String(url).split("?")[0] === "/admin/shifts/timesheet") return jsonRes({ rows: [SHEET(1, 21_090), SHEET(9, 30)] });
    if (String(url).split("?")[0] === "/admin/stats/chatting-stats") {
      const prior = new URL(String(url), "http://relay.test").searchParams.get("from") === PRIOR_FROM;
      return jsonRes({ employees: prior ? priorEmployees : employees, attribution_fallback: null });
    }
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("ChattingStatsTable", () => {
  it("requests the report's range and shows each Employee's direct, mass and priority mass sales, highest sales first", async () => {
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    const table = await screen.findByRole("table");
    const url = new URL(String(fetchMock.mock.calls[0][0]), "http://relay.test");
    expect([url.searchParams.get("from"), url.searchParams.get("to")]).toEqual([FROM, TO]);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[0].textContent)).toEqual(["Alpha One", "Beta Two"]);
    const alpha = rows[0].textContent ?? "";
    for (const text of ["Creator Eleven", "$900", "$450", "$75", "10.00%", "25.00%", "3m 05s", "8h", "50.00"]) {
      expect(alpha).toContain(text);
    }
    expect(rows[1].textContent).toContain("2 creators");
    expect(within(table).getByText("OF mass messages sales").getAttribute("title"))
      .toBe("Sales generated from OF mass messages sent by employee");
  });

  it("sorts by a clicked column, and again the other way", async () => {
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    const table = await screen.findByRole("table");
    fireEvent.click(within(table).getByText("Employees"));
    const first = () => within(within(table).getAllByRole("row")[1]).getAllByRole("cell")[0].textContent;
    await waitFor(() => expect(first()).toBe("Alpha One"));
    fireEvent.click(within(table).getByText(/^Employees/));
    await waitFor(() => expect(first()).toBe("Beta Two"));
  });

  it("leaves out the clocked-time columns a chatter is not sent", async () => {
    employees = [{ ...ROW, clocked_minutes: null, sales_per_clocked_hour_cents: null, messages_per_clocked_hour: null,
      fans_chatted_per_clocked_hour: null }];
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    const table = await screen.findByRole("table");
    expect(within(table).queryByText("Clocked hours")).toBeNull();
    expect(within(table).queryByText("Sales per clocked hour")).toBeNull();
    expect(within(table).getByText("Response time")).toBeTruthy();
  });

  it("shows each figure's change against the window before, with one more read", async () => {
    employees = [ROW];
    priorEmployees = [{ ...ROW, sales_cents: 100000, ppv_sales_cents: 150000, tip_sales_cents: 0,
      avg_reply_seconds: 370, fans_chatted: 40 }];
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} priorFrom={PRIOR_FROM} priorTo={PRIOR_TO} />);
    const table = await screen.findByRole("table");
    await waitFor(() => expect(fetchMock.mock.calls.map(([u]) => {
      const q = new URL(String(u), "http://relay.test").searchParams;
      return `${q.get("from")} ${q.get("to")}`;
    }).sort()).toEqual([`${FROM} ${TO}`, `${PRIOR_FROM} ${PRIOR_TO}`].sort()));
    const cells = () => within(within(table).getAllByRole("row")[1]).getAllByRole("cell");
    await waitFor(() => expect(cells()[2].textContent).toBe("$1,500↑50.00%"));
    expect(within(cells()[2]).getByRole("img", { name: "rising" })).toBeTruthy();
    expect(cells()[3].textContent).toBe("$1,200↓20.00%");
    expect(within(cells()[3]).getByRole("img", { name: "falling" })).toBeTruthy();
    expect(cells()[4].textContent).toBe("$300-");
    expect(cells()[5].textContent).toBe("$9000.00%");
    const cell = (label: string) => {
      const heads = within(table).getAllByRole("columnheader").map((h) => h.textContent);
      return cells()[heads.findIndex((h) => h?.startsWith(label))];
    };
    const change = (label: string) => cell(label).querySelector("div")!;
    expect(change("Fans chatted").textContent).toBe("↑100.00%");
    expect(change("Fans chatted")).toHaveClass("text-ok");
    expect(change("Response time").textContent).toBe("↓50.00%");
    expect(within(cell("Response time")).getByRole("img", { name: "falling" })).toBeTruthy();
    expect(change("Response time")).toHaveClass("text-ok");
    expect(change("PPV sales")).toHaveClass("text-pink");
  });

  it("makes no second read without the window before", async () => {
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    await screen.findByRole("table");
    expect(fetchMock.mock.calls).toHaveLength(1);
  });

  it("asks for the Chatter role's Employees only when told to, in both windows", async () => {
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} priorFrom={PRIOR_FROM} priorTo={PRIOR_TO} chatterOnly />);
    await screen.findByRole("table");
    await waitFor(() => expect(fetchMock.mock.calls).toHaveLength(2));
    for (const [u] of fetchMock.mock.calls) {
      expect(new URL(String(u), "http://relay.test").searchParams.get("chatter_only")).toBe("true");
    }
  });

  it("exports the rows on screen in total, each Employee by day and by Creator, only the Employees shown", async () => {
    let blob: Blob | null = null;
    const saved = { create: URL.createObjectURL, revoke: URL.revokeObjectURL };
    URL.createObjectURL = vi.fn((b: Blob) => { blob = b; return "blob:employee-reports"; });
    URL.revokeObjectURL = vi.fn();
    onTestFinished(() => { URL.createObjectURL = saved.create; URL.revokeObjectURL = saved.revoke; });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    employees = [ROW];
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string) => {
      const u = new URL(String(url), "http://relay.test");
      if (u.pathname === "/admin/stats/chatting-stats" && u.searchParams.get("bucket")) {
        const point = { sales_cents: 0, direct_messages_sent: 0, direct_ppvs_sent: 0, ppvs_unlocked: 0, fans_chatted: 0 };
        return jsonRes({ bucket: u.searchParams.get("bucket"), attribution_fallback: null,
          series: [{ ...point, start: "2026-09-15T00:00" }, { ...point, start: "2026-09-16T00:00" }],
          by_employee: { "1": [{ ...point, sales_cents: 12345, direct_messages_sent: 7 }, point], "9": [point, point] } });
      }
      if (u.pathname === "/admin/stats/per-employee") {
        const acct = { account_id: "11", account_nickname: "Creator Eleven", messages_sent: 400, ppv_conversions: 10,
          revenue_cents: 150000, revenue_by_kind: { ppv: 120000, tip: 30000 } };
        return jsonRes({ attribution_fallback: null, employees: [
          { employee_id: 1, display_name: "Alpha One", per_account: [acct] },
          { employee_id: null, display_name: "Unattributed", per_account: [{ ...acct, account_id: "12" }] }] });
      }
      return base(url);
    });
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} chatterOnly />);
    await screen.findByRole("table");
    const card = screen.getByLabelText("Chatting statistics");
    fireEvent.click(within(card).getByRole("button", { name: "Export" }));
    fireEvent.click(screen.getByLabelText("Display by day"));
    fireEvent.click(screen.getByLabelText("Display by creator"));
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    await waitFor(() => expect(blob).not.toBeNull());
    const lines = (await blob!.text()).split("\n");
    expect(lines[0]).toBe("Total");
    expect(lines[1]).toMatch(/^Employee,Creators,Sales,PPV sales,Tips,.*,Response time \(seconds\),Clocked hours,/);
    expect(lines[2]).toMatch(/^Alpha One,Creator Eleven,1500,1200,300,900,75,450,400,40,10,10,25,80,8,10,150,12000,185,8,150,50,10$/);
    expect(lines.slice(3)).toEqual([
      "", "By day", "Employee,Day,Sales,Direct messages sent,Direct PPVs sent,PPVs unlocked,Fans chatted",
      "Alpha One,2026-09-15,123.45,7,0,0,0", "Alpha One,2026-09-16,0,0,0,0,0",
      "", "By creator", "Employee,Creator,Sales,PPV sales,Tips,Messages sent,PPV conversions",
      "Alpha One,Creator Eleven,1500,1200,300,400,10",
    ]);
    const reads = fetchMock.mock.calls.map(([u]) => new URL(String(u), "http://relay.test"));
    const day = reads.find((u) => u.searchParams.get("bucket"))!;
    expect([day.searchParams.get("bucket"), day.searchParams.get("chatter_only"), day.searchParams.get("from")])
      .toEqual(["day", "true", FROM]);
    const per = reads.find((u) => u.pathname === "/admin/stats/per-employee")!;
    expect([per.searchParams.get("by_account"), per.searchParams.get("chatter_only")]).toEqual(["true", "true"]);
  });

  it("shows the four wired KPI cards over the table, computed from the rows, pending sales in Total sales", async () => {
    employees = [ROW, { ...IDLE, sales_cents: 2500, ppvs_unlocked: 2, direct_ppvs_sent: 10, replies: 10,
      avg_reply_seconds: 65 }];
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    await screen.findByRole("table");
    const card = (name: string) => screen.getByRole("group", { name });
    expect(within(card("Total sales")).getByText("$1,525")).toBeInTheDocument();
    expect(within(card("Unlock rate")).getByText("24.00%")).toBeInTheDocument();
    expect(within(card("Average response time (all replies)")).getByText("2m 35s")).toBeInTheDocument();
    expect(within(card("Total number of scheduled hours")).getByText("-")).toBeInTheDocument();
    expect(card("Total number of scheduled hours")).not.toHaveAttribute("title");
    expect(screen.queryByRole("group", { name: "Average response time (based on scheduled hours)" })).toBeNull();
    expect(screen.getByText(/^Percentage changes are calculated/)).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText("PPV sales")).toHaveClass("bg-bg-elev-2");
  });

  it("draws the chatter-role checkbox in its title row when the page owns it, and the empty state with no rows", async () => {
    employees = [];
    const onChatterOnly = vi.fn();
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} onChatterOnly={onChatterOnly} />);
    expect(await screen.findByText("No chatting in this window.")).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Total sales" })).getByText("$0")).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Unlock rate" })).getByText("-")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: "Show employees with chatter role only" }));
    expect(onChatterOnly).toHaveBeenCalledWith(true);
    expect(screen.queryByRole("button", { name: "Export" })).toBeNull();
  });

  it("Total number of scheduled hours sums the Timesheet's scheduled minutes for an owner (it read \"-\")", async () => {
    owner = true;
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    const card = () => screen.getByRole("group", { name: "Total number of scheduled hours" });
    await waitFor(() => expect(within(card()).getByText("352h")).toBeInTheDocument());
    expect(card()).not.toHaveAttribute("title");
    const sheet = fetchMock.mock.calls.map(([u]) => new URL(String(u), "http://relay.test"))
      .find((u) => u.pathname === "/admin/shifts/timesheet")!;
    expect(sheet.searchParams.get("group")).toBe("employee");
    expect(screen.queryByRole("group", { name: "Average response time (based on scheduled hours)" })).toBeNull();
  });

  it("chatter role only: scheduled hours of every Chatter-role Employee, one with no chatting too (not only the rows')", async () => {
    owner = true;
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string) => String(url).split("?")[0] === "/admin/stats/chatting-stats"
      ? jsonRes({ employees: [ROW], attribution_fallback: null, chatter_ids: [1, 9] }) : base(url));
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} chatterOnly />);
    const card = () => screen.getByRole("group", { name: "Total number of scheduled hours" });
    await waitFor(() => expect(within(card()).getByText("352h")).toBeInTheDocument());
  });

  it("ticking chatter role only: scheduled hours wait for the Chatter roster (loading), never 0h from the last read", async () => {
    owner = true;
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    let answer: (r: Response) => void = () => {};
    fetchMock.mockImplementation(async (url: string) => String(url).includes("chatter_only=true")
      ? new Promise<Response>((resolve) => { answer = resolve; }) : base(url));
    const { rerender } = renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    const card = () => screen.getByRole("group", { name: "Total number of scheduled hours" });
    await waitFor(() => expect(within(card()).getByText("352h")).toBeInTheDocument());
    rerender(<ChattingStatsTable from={FROM} to={TO} chatterOnly />);
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("chatter_only=true"))).toBe(true));
    expect(within(card()).getByText("…")).toBeInTheDocument();
    expect(within(card()).queryByText("0h")).toBeNull();
    answer(jsonRes({ employees: [ROW], attribution_fallback: null, chatter_ids: [1] }));
    await waitFor(() => expect(within(card()).getByText("351.5h")).toBeInTheDocument());
  });

  it.each([
    [null, false, "-"],
    [[] as TimesheetRow[], false, "0h"],
    [[SHEET(1, 90), SHEET(9, 60)], false, "2.5h"],
    [[SHEET(1, 90), SHEET(9, 60)], true, "1.5h"],
    [[SHEET(1, 205_551)], false, "3,425.9h"],
  ])("scheduled hours from %j (chatterOnly %s) -> %s", (sheet, chatterOnly, value) => {
    const k = chattingKpis([ROW], sheet, chatterOnly, null, [1]).find((c) => c.label === "Total number of scheduled hours")!;
    expect(k.value).toBe(value);
  });

  it("says why scheduled hours read \"-\" when the Timesheet refuses the range (422), under the card's label", async () => {
    owner = true;
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string) => String(url).split("?")[0] === "/admin/shifts/timesheet"
      ? jsonRes({ detail: "the range is at most 42 days" }, 422) : base(url));
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    const card = () => screen.getByRole("group", { name: "Total number of scheduled hours" });
    await waitFor(() => expect(within(card()).getByText("Not shown: the range is at most 42 days.")).toBeInTheDocument());
    expect(within(card()).getByText("-")).toBeInTheDocument();
    expect(card()).not.toHaveAttribute("title");
    const k = chattingKpis([ROW], null, false, "x").find((c) => c.label === "Total number of scheduled hours")!;
    expect([k.value, k.note]).toEqual(["-", "Not shown: x."]);
    expect(chattingKpis([ROW], [], false, "x").find((c) => c.label === "Total number of scheduled hours")!.note)
      .toBeUndefined();
  });

  it("Total sales stays the USD figure and names each other currency beside it", () => {
    const eur = { ...ROW, employee_id: 2, sales_cents: 0, subtotals: [{ currency: "USD", cents: 0 }, { currency: "EUR", cents: 261 }] };
    const total = (rows: ChattingStatsRow[]) => chattingKpis(rows).find((c) => c.label === "Total sales")!.value;
    expect(total([ROW])).toBe("$1,500");
    expect(total([{ ...ROW, subtotals: [{ currency: "USD", cents: 150000 }] }, eur])).toBe("$1,500 · €2.61");
  });

  it("formats response times", () => {
    expect([fmtReplyTime(null), fmtReplyTime(45.4), fmtReplyTime(185), fmtReplyTime(7620)])
      .toEqual(["—", "45s", "3m 05s", "2h 07m"]);
  });

  it("partial current or prior stats: labelled, Export stays open, Retry refetches only the partial reads and clears the label", async () => {
    let healed = false;
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).split("?")[0] === "/admin/stats/chatting-stats") {
        const prior = new URL(String(url), "http://relay.test").searchParams.get("from") === PRIOR_FROM;
        return jsonRes({ employees: [ROW], attribution_fallback: null, ...(prior && !healed ? { failedCells: ["s03"] } : {}) });
      }
      return base(url);
    });
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} priorFrom={PRIOR_FROM} priorTo={PRIOR_TO} />);
    const label = await screen.findByText(/Partial data · s03 unavailable/);
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();
    const reads = () => fetchMock.mock.calls.filter(([u]) => String(u).startsWith("/admin/stats/chatting-stats"))
      .map(([u]) => new URL(String(u), "http://relay.test").searchParams.get("from"));
    expect(reads().sort()).toEqual([FROM, PRIOR_FROM].sort());
    healed = true;
    fireEvent.click(within(label).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.queryByText(/Partial data/)).toBeNull());
    expect(reads().slice(2)).toEqual([PRIOR_FROM]);
  });

  it("a partial window before shows no change against it, never a misleading rise", async () => {
    employees = [ROW];
    priorEmployees = [{ ...ROW, sales_cents: 100000 }];
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).split("?")[0] !== "/admin/stats/chatting-stats") return jsonRes({ rows: [] });
      const prior = new URL(String(url), "http://relay.test").searchParams.get("from") === PRIOR_FROM;
      return jsonRes(prior ? { employees: priorEmployees, attribution_fallback: null, failedCells: ["s03"] }
        : { employees, attribution_fallback: null });
    });
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} priorFrom={PRIOR_FROM} priorTo={PRIOR_TO} />);
    await screen.findByText(/Partial data · s03 unavailable/);
    const table = screen.getByRole("table");
    expect(within(within(table).getAllByRole("row")[1]).getAllByRole("cell")[2].textContent).toBe("$1,500-");
    expect(within(table).queryAllByRole("img", { name: /rising|falling/ })).toHaveLength(0);
  });

  it("a Data Cell missing marks each per-clocked-hour rate partial, not only the page", async () => {
    employees = [ROW];
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string) => String(url).split("?")[0] === "/admin/stats/chatting-stats"
      ? jsonRes({ employees, attribution_fallback: null, failedCells: ["s03"], clockedState: "ratesPartial" }) : base(url));
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    await screen.findByText(/Partial data · s03 unavailable/);
    const marks = screen.getAllByText("partial");
    expect(marks).toHaveLength(3);
    expect(marks[0].getAttribute("title")).toMatch(/reads low/);
  });

  it("Export waits while the last window's rows stand in for new dates", async () => {
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    let answer: (r: Response) => void = () => {};
    fetchMock.mockImplementation(async (url: string) =>
      new URL(String(url), "http://relay.test").searchParams.get("from") === PRIOR_FROM
        ? new Promise<Response>((resolve) => { answer = resolve; }) : base(url));
    const { rerender } = renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    await screen.findByRole("table");
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();
    rerender(<ChattingStatsTable from={PRIOR_FROM} to={PRIOR_TO} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Export" })).toBeDisabled());
    answer(jsonRes({ employees: [ROW], attribution_fallback: null }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Export" })).toBeEnabled());
  });

  it("Control missing keeps the clocked columns, blank, under the partial label (not dropped like a chatter's)", async () => {
    employees = [{ ...ROW, clocked_minutes: null, sales_per_clocked_hour_cents: null, messages_per_clocked_hour: null,
      fans_chatted_per_clocked_hour: null }];
    const base = fetchMock.getMockImplementation() as (url: string) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string) => String(url).split("?")[0] === "/admin/stats/chatting-stats"
      ? jsonRes({ employees, attribution_fallback: null, failedCells: ["s01"], clockedState: "missing" }) : base(url));
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    await screen.findByText(/Partial data · s01 unavailable/);
    const table = screen.getByRole("table");
    const heads = within(table).getAllByRole("columnheader").map((h) => h.textContent);
    const at = heads.findIndex((h) => h?.startsWith("Clocked hours"));
    expect(at).toBeGreaterThan(0);
    expect(within(within(table).getAllByRole("row")[1]).getAllByRole("cell")[at].textContent).toBe("—");
  });

  it("renders a sticky thead inside a bounded vertical scroll container", async () => {
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    const table = await screen.findByRole("table");
    expect(table.parentElement!.className).toContain("max-h-[calc(100dvh-260px)]");
    expect(table.parentElement!.className).toContain("overflow-auto");
    expect(table.querySelector("thead")!.className).toContain("sticky");
    expect(table.querySelector("thead")!.className).toContain("top-0");
  });

  it("gates Employee and Creators column pins to md: so phones keep horizontal space", async () => {
    renderWithProviders(<ChattingStatsTable from={FROM} to={TO} />);
    const table = await screen.findByRole("table");
    const [empTh, creatorsTh] = Array.from(table.querySelectorAll("thead th"));
    expect(empTh.className).toContain("md:sticky");
    expect(empTh.className.split(/\s+/)).not.toContain("sticky");
    expect(creatorsTh.className).toContain("md:sticky");
    expect(creatorsTh.className.split(/\s+/)).not.toContain("sticky");
  });
});
