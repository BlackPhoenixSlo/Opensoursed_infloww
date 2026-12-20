import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const { tippers } = vi.hoisted(() => ({ tippers: { data: {} as unknown, refetch: vi.fn() } }));
vi.mock("@/hooks/useTopTippers", () => ({
  buildTopTippersQuery: () => "",
  useTopTippers: () => ({ data: tippers.data, refetch: tippers.refetch }),
}));
vi.mock("@/components/messages/CsvExportButton", () => ({ default: () => null }));

import TopTippersCard from "@/components/messages/TopTippersCard";

afterEach(cleanup);

describe("TopTippersCard", () => {
  it("shows other-currency tips beside the USD-only leaderboard", () => {
    tippers.data = { rows: [], subtotals: [{ currency: "USD", cents: 0 }, { currency: "BRL", cents: 1234 }] };
    render(<TopTippersCard from="2026-11-01" to="2026-11-30" />);
    expect(screen.getByTitle(/Other currencies/)).toHaveTextContent("R$12.34");
  });

  it("one non-USD Creator's tippers read in its currency, its own subtotal not repeated", () => {
    const fan = { username: "eva", display_name: null, avatar_url: null };
    tippers.data = {
      currency: "EUR", subtotals: [{ currency: "EUR", cents: 2011 }],
      rows: [{ rank: 1, fan_id: 1, account_id: "e", fan, total_cents: 2011, tip_count: 1, last_tip_at: null, currency: "EUR" }],
    };
    render(<TopTippersCard from="2026-11-01" to="2026-11-30" />);
    expect(screen.getByText("€20.11")).toBeTruthy();
    expect(screen.queryByTitle(/Other currencies/)).toBeNull();
  });

  it("a partial leaderboard offers Retry, which refetches it", () => {
    tippers.data = { rows: [], failedCells: ["s03"] };
    render(<TopTippersCard from="2026-11-01" to="2026-11-30" />);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(tippers.refetch).toHaveBeenCalledOnce();
  });
});
