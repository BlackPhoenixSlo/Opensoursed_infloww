import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import type { SaleNeedingAttribution } from "@/hooks/useStats";
import { RelayError } from "@/lib/relay";

const row = (id: number, currency: string, amount_cents: number): SaleNeedingAttribution => ({
  id, account_id: "a", fan_id: 1, kind: "tip", status: "pending", amount_cents, currency, occurred_at: null,
  description: `sale ${id}`, attributed_employee_id: null, attributed_employee_name: null, candidate_chatters: [] });

const h = vi.hoisted(() => ({ mutate: vi.fn(), rows: null as SaleNeedingAttribution[] | null }));

vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: { id: 1 } }) }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ roster: [] }) }));
vi.mock("@/hooks/useAccounts", () => ({ useAccounts: () => ({ data: { accounts: [{ id: "a" }, { id: "900539700124344320", nickname: "Nova Reyes" }] }, isLoading: false }) }));
vi.mock("@/hooks/useStats", () => ({
  useAttributeTip: () => ({ mutate: h.mutate, isPending: false }),
  useSalesNeedingAttribution: () => ({
    data: { rows: h.rows ?? [row(1, "USD", 500), row(2, "BRL", 1050), row(3, "BRL", 200)] },
    isLoading: false, isError: false, isFetching: false, isPlaceholderData: false,
  }),
}));

import SalesNeedingAttributionCard from "@/components/stats/SalesNeedingAttributionCard";

afterEach(() => { cleanup(); h.rows = null; h.mutate.mockReset(); });

describe("SalesNeedingAttributionCard", () => {
  it("prices each sale in its currency and keeps other currencies out of the USD total", () => {
    render(<SalesNeedingAttributionCard from={null} to={null} />);
    expect(screen.getByRole("heading")).toHaveTextContent(/· \$5 · R\$12\.50$/);
    expect(screen.getByTitle(/Other currencies/)).toHaveTextContent("R$12.50");
    expect(screen.getByText("R$10.50")).toBeInTheDocument();
    expect(screen.getAllByText("$5")).toHaveLength(2);
  });

  it("Assign and Clear send the row's current Employee as expect, and a sale changed since shows a refresh hint", () => {
    h.rows = [
      { ...row(1, "USD", 500), candidate_chatters: [{ employee_id: 7, name: "Alpha One", last_at: null }] },
      { ...row(2, "USD", 300), attributed_employee_id: 8, attributed_employee_name: "Beta Two" },
    ];
    render(<SalesNeedingAttributionCard from={null} to={null} />);
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Alpha One" }));
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(h.mutate.mock.calls.map(([vars]) => vars)).toEqual([
      { txId: 1, accountId: "a", employeeId: 7, attributed: null },
      { txId: 2, accountId: "a", employeeId: null, attributed: 8 },
    ]);
    act(() => h.mutate.mock.calls[0][1].onError(new RelayError(409, { detail: "Sale changed since — refresh" })));
    expect(screen.getByRole("alert")).toHaveTextContent("Not moved: Sale changed since — refresh.");
  });

  it("a Clear retried after an unconfirmed write and a refresh still expects the Employee it first saw", () => {
    h.rows = [{ ...row(2, "USD", 300), attributed_employee_id: 8, attributed_employee_name: "Beta Two" }];
    const { rerender } = render(<SalesNeedingAttributionCard from={null} to={null} />);
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    act(() => h.mutate.mock.calls[0][1].onError(new RelayError(504, null)));
    expect(screen.getByRole("alert")).toHaveTextContent(/^Unconfirmed: .* Retry is safe\.$/);
    h.rows = [{ ...row(2, "USD", 300), attributed_employee_id: 9, attributed_employee_name: "Gamma Chatter" }];
    rerender(<SalesNeedingAttributionCard from={null} to={null} />);
    expect(screen.getByText("→ Gamma Chatter")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(h.mutate.mock.calls.map(([vars]) => vars.attributed)).toEqual([8, 8]);
  });

  it("shows creator nickname and exact Fansly fan id when description is missing", () => {
    h.rows = [{
      ...row(4, "USD", 1000),
      account_id: "900539700124344320",
      fan_id: "900539700124344321",
      description: null,
    }];
    render(<SalesNeedingAttributionCard from={null} to={null} />);
    expect(screen.getByText("fan 900539700124344321 · Nova Reyes")).toBeInTheDocument();
    expect(screen.queryByText(/900539700124344320/)).toBeNull();
  });
});
