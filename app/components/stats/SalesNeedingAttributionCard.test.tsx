import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import type { SaleNeedingAttribution } from "@/hooks/useStats";

const row = (id: number, currency: string, amount_cents: number): SaleNeedingAttribution => ({
  id, account_id: "a", fan_id: 1, kind: "tip", status: "pending", amount_cents, currency, occurred_at: null,
  description: `sale ${id}`, attributed_employee_id: null, attributed_employee_name: null, candidate_chatters: [] });

vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: { id: 1 } }) }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ roster: [] }) }));
vi.mock("@/hooks/useAccounts", () => ({ useAccounts: () => ({ data: { accounts: [{ id: "a" }] }, isLoading: false }) }));
vi.mock("@/hooks/useStats", () => ({
  useAttributeTip: () => ({ mutate: vi.fn(), isPending: false }),
  useSalesNeedingAttribution: () => ({
    data: { rows: [row(1, "USD", 500), row(2, "BRL", 1050), row(3, "BRL", 200)] },
    isLoading: false, isError: false, isFetching: false, isPlaceholderData: false,
  }),
}));

import SalesNeedingAttributionCard from "@/components/stats/SalesNeedingAttributionCard";

afterEach(cleanup);

describe("SalesNeedingAttributionCard", () => {
  it("prices each sale in its currency and keeps other currencies out of the USD total", () => {
    render(<SalesNeedingAttributionCard from={null} to={null} />);
    expect(screen.getByRole("heading")).toHaveTextContent(/· \$5 · R\$12\.50$/);
    expect(screen.getByTitle(/Other currencies/)).toHaveTextContent("R$12.50");
    expect(screen.getByText("R$10.50")).toBeInTheDocument();
    expect(screen.getAllByText("$5")).toHaveLength(2);
  });
});
