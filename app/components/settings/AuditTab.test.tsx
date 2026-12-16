import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

const cells = vi.hoisted(() => ({ on: false }));
vi.mock("@/lib/relay", async (orig) => ({ ...(await orig<object>()), relay: { get: vi.fn() } }));
vi.mock("@/lib/cellFlag", () => ({ cellMode: () => cells.on }));
vi.mock("@/hooks/useRoster", () => ({ useRoster: () => ({ rows: [] }) }));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [{ id: "acc1", nickname: "Ruby" }] }));

import { renderWithProviders } from "@/test-utils";
import { relay } from "@/lib/relay";
import AuditTab from "@/components/settings/AuditTab";
import { dayBound } from "@/components/settings/auditFilters";
import { forgetCellMap } from "@/lib/cellMap";

const get = relay.get as unknown as Mock;
afterEach(() => { cleanup(); get.mockReset(); cells.on = false; forgetCellMap(); });

describe("AuditTab", () => {
  it("shows the label beside the raw action, and the raw action alone when unmapped", async () => {
    get.mockResolvedValue({ limit: 50, offset: 0, actions: [
      { id: 2, employee_id: null, account_id: null, action: "DELETE /admin/employees/4", label: "Deactivated an employee",
        target_type: null, target_id: null, payload: null, at: "2026-10-20T10:00:00" },
      { id: 1, employee_id: null, account_id: null, action: "POST /admin/zzz", label: null,
        target_type: null, target_id: null, payload: null, at: "2026-10-20T09:00:00" },
    ] });
    renderWithProviders(<AuditTab />);
    expect(await screen.findByText("Deactivated an employee")).toBeInTheDocument();
    expect(screen.getByText("DELETE /admin/employees/4")).toBeInTheDocument();
    expect(screen.getByText("POST /admin/zzz")).toBeInTheDocument();
  });

  it("says which access token made a row; a browser row says nothing", async () => {
    get.mockResolvedValue({ limit: 50, offset: 0, actions: [
      { id: 2, employee_id: null, account_id: null, action: "POST /admin/zzz", label: null,
        target_type: null, target_id: null, payload: null, at: "2026-10-20T10:00:00", via: "token claude desktop" },
      { id: 1, employee_id: null, account_id: null, action: "POST /admin/yyy", label: null,
        target_type: null, target_id: null, payload: null, at: "2026-10-20T09:00:00", via: null },
    ] });
    renderWithProviders(<AuditTab />);
    expect(await screen.findByText("via token claude desktop")).toBeInTheDocument();
    expect(screen.getAllByText(/^via /)).toHaveLength(1);
  });

  it("sends the picked days as from/to bounds", async () => {
    get.mockResolvedValue({ limit: 50, offset: 0, actions: [] });
    renderWithProviders(<AuditTab />);
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-10-01" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-10-03" } });
    await waitFor(() => {
      const qs = new URLSearchParams(String(get.mock.lastCall?.[0]).split("?")[1]);
      expect(qs.get("from")).toBe(new Date(2026, 9, 1).toISOString());
      expect(qs.get("to")).toBe(new Date(2026, 9, 4).toISOString());
    });
  });

  it("hides system writes by default and asks for them when ticked", async () => {
    get.mockResolvedValue({ limit: 50, offset: 0, actions: [] });
    renderWithProviders(<AuditTab />);
    const qs = () => new URLSearchParams(String(get.mock.lastCall?.[0]).split("?")[1]);
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(qs().get("include_background")).toBeNull();
    fireEvent.click(screen.getByLabelText("Show system writes"));
    await waitFor(() => expect(qs().get("include_background")).toBe("true"));
  });

  it("asks the relay for one action type when picked, and every type by default", async () => {
    get.mockResolvedValue({ limit: 50, offset: 0, actions: [] });
    renderWithProviders(<AuditTab />);
    const qs = () => new URLSearchParams(String(get.mock.lastCall?.[0]).split("?")[1]);
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(qs().get("kind")).toBeNull();
    fireEvent.click(screen.getByRole("combobox", { name: "Action type" }));
    fireEvent.click(await screen.findByRole("option", { name: "Messages sent" }));
    await waitFor(() => expect(qs().get("kind")).toBe("sends"));
    expect(await screen.findByText("No audit entries for this filter.")).toBeInTheDocument();
  });

  it("names the creator instead of the raw account id", async () => {
    get.mockResolvedValue({ limit: 50, offset: 0, actions: [
      { id: 1, employee_id: null, account_id: "acc1", action: "POST /admin/x", label: "Did x",
        target_type: null, target_id: null, payload: null, at: "2026-10-20T09:00:00" },
    ] });
    renderWithProviders(<AuditTab />);
    expect((await screen.findAllByText("Ruby")).length).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { name: "Audit log" })).toBeInTheDocument();
  });

  const act = (id: number, action: string, at: string) => ({ id, employee_id: null, account_id: "acc1", action, label: null,
    target_type: null, target_id: null, payload: null, at });

  async function pickRuby() {
    renderWithProviders(<AuditTab />);
    fireEvent.click(screen.getAllByRole("combobox").find((c) => c.textContent?.includes("All creators"))!);
    fireEvent.click(await screen.findByRole("option", { name: /Ruby/ }));
  }

  const cellMap = (cell: string) => ({ actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: [cell], control: "ctl",
    accounts: [{ platform: "onlyfans", account_id: "acc1", cell }] });
  type Opts = { cellId?: string | null };
  function serve(cell: string, audit: (o: Opts) => unknown[]) {
    cells.on = true;
    get.mockImplementation(async (p: string, o: Opts) => (p === "/auth/cells" ? cellMap(cell)
      : { limit: 50, offset: 0, actions: audit(o) }));
  }
  const auditCalls = () => get.mock.calls.filter(([p]) => String(p).includes("account_id=acc1")).map(([, o]) => o);

  it("one Creator in Cell mode reads its Cell and Control, newest first", async () => {
    serve("s02", (o) => (o.cellId === "ctl" ? [act(9, "clock.in", "2026-10-20T11:00:00")]
      : o.cellId === "s02" ? [act(1, "send_message", "2026-10-20T10:00:00")] : []));
    await pickRuby();
    await screen.findByText("clock.in");
    const text = document.body.textContent ?? "";
    expect(text.indexOf("clock.in")).toBeLessThan(text.indexOf("send_message"));
    expect(auditCalls()).toEqual(expect.arrayContaining([{ cellId: "s02" }, { cellId: "ctl" }]));
  });

  it("Control down still shows the Creator's rows and names Control missing", async () => {
    serve("s02", (o) => {
      if (o.cellId === "ctl") throw new Error("down");
      return o.cellId === "s02" ? [act(1, "send_message", "2026-10-20T10:00:00")] : [];
    });
    await pickRuby();
    expect(await screen.findByText("send_message")).toBeInTheDocument();
    expect(await screen.findByTestId("missing-cells")).toHaveTextContent("ctl");
  });

  it("Creator Cell down → marked missing", async () => {
    serve("s02", (o) => {
      if (o.cellId === "s02") throw new Error("down");
      return [act(9, "clock.in", "2026-10-20T11:00:00")];
    });
    await pickRuby();
    expect(await screen.findByText("clock.in")).toBeInTheDocument();
    expect(await screen.findByTestId("missing-cells")).toHaveTextContent("s02");
  });

  it("Creator on Control → one read, no dupes", async () => {
    serve("ctl", () => [act(1, "send_message", "2026-10-20T10:00:00")]);
    await pickRuby();
    expect(await screen.findAllByText("send_message")).toHaveLength(1);
    expect(auditCalls()).toEqual([{ cellId: "ctl" }]);
  });

  it("Creator missing from Cell map → refreshes once and marks missing instead of empty", async () => {
    cells.on = true;
    get.mockImplementation(async (p: string) => (p === "/auth/cells"
      ? { actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02"], control: "ctl", accounts: [] }
      : { limit: 50, offset: 0, actions: [] }));
    await pickRuby();
    expect(await screen.findByTestId("missing-cells")).toHaveTextContent("unknown");
    expect(screen.queryByText("No audit entries for this filter.")).not.toBeInTheDocument();
  });

  it("dayBound ignores an empty or partial day", () => {
    expect(dayBound("", 0)).toBe("");
    expect(dayBound("2026-10", 1)).toBe("");
  });
});
