import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn() } }));
vi.mock("@/hooks/useRoster", () => ({ useRoster: () => ({ rows: [] }) }));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [{ id: "acc1", nickname: "Ruby" }] }));

import { renderWithProviders } from "@/test-utils";
import { relay } from "@/lib/relay";
import AuditTab from "@/components/settings/AuditTab";
import { dayBound } from "@/components/settings/auditFilters";

const get = relay.get as unknown as Mock;
afterEach(() => { cleanup(); get.mockReset(); });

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

  it("dayBound ignores an empty or partial day", () => {
    expect(dayBound("", 0)).toBe("");
    expect(dayBound("2026-10", 1)).toBe("");
  });
});
