import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn() } };
});
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));
vi.mock("@/contexts/UserContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => null,
}));

import CompetitorReports from "@/components/home/CompetitorReports";
import { relay, RelayError } from "@/lib/relay";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";

const get = relay.get as unknown as Mock;
const APPLIED = { preferences: { tz: null, report_tz: "UTC", week_start: "monday" } };
const CREATOR = {
  account_id: "acc-1", display_name: "Creator A", currency: "USD",
  revenue_by_kind: { subscription: 15000, tip: 10000 }, pending_by_kind: {},
  total_revenue_cents: 25000, total_net_revenue_cents: 20000, net_missing_count: 0,
  pending_revenue_cents: 0, pending_clears_by: null, messages_sent: 0, ppv_conversions: 0,
  new_subs_count: 0, active_subs_count: 0, ltv_cents: null, arpu_cents: null,
};
const KIND_ROWS = [
  { kind: "subscription", total_cents: 15000, count: 1, net_cents: 12000 },
  { kind: "tip", total_cents: 10000, count: 1, net_cents: 8000 },
];

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return { ...render(<QueryClientProvider client={client}><CompetitorReports /></QueryClientProvider>), client };
}

describe("CompetitorReports in Cell mode", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-10-16T12:00:00Z"));
    const marker = document.createElement("meta");
    marker.name = "oi-cells";
    document.head.append(marker);
    resetCellFlagForTests();
  });
  afterEach(() => {
    cleanup();
    forgetCellMap();
    document.head.querySelector('meta[name="oi-cells"]')?.remove();
    resetCellFlagForTests();
    vi.useRealTimers();
    get.mockReset();
    window.history.replaceState(null, "", "/");
  });

  it("merges selected Creator revenue in Cells and degrades partially with failedCells if a selected Cell fails", async () => {
    const accounts = ["acc-1", "acc-2", "acc-3"].map((account_id, i) => ({
      account_id, platform: "onlyfans", cell: `s0${i + 2}`,
    }));
    let fail = false;
    get.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return { actor: "owner", grant_gen: 1, placement_gen: 1, accounts, cells: accounts.map((a) => a.cell) };
      if (path.startsWith("/admin/settings/applied")) return APPLIED;
      if (path.startsWith("/admin/stats/per-model")) {
        return { per_model: accounts.filter((a) => a.cell === ctx?.cellId)
          .map((a) => ({ ...CREATOR, account_id: a.account_id, display_name: a.account_id })) };
      }
      if (path.startsWith("/admin/stats/revenue")) {
        const id = new URLSearchParams(path.split("?")[1]).get("account_id");
        if (id && !accounts.some((a) => a.account_id === id && a.cell === ctx?.cellId)) throw new Error("not_owner");
        if (id === "acc-2" && fail) throw new RelayError(500, { detail: "boom" });
        return { rows: id ? KIND_ROWS : [] };
      }
      return { rows: [] };
    });
    const { client } = renderCard();
    await screen.findByRole("cell", { name: "acc-3" });
    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    fireEvent.click(screen.getByRole("button", { name: /^Creator$/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: "acc-3" }));
    const selected = ["competitor", "revenue-kind", "acc-1,acc-2"];
    await waitFor(() => {
      const current = client.getQueriesData<{ rows: typeof KIND_ROWS }>({ queryKey: selected });
      expect(current.some(([, data]) => data?.rows.some((r) => r.kind === "subscription" && r.net_cents === 24000))).toBe(true);
    });
    fail = true;
    await act(async () => { await client.invalidateQueries({ queryKey: selected }); });
    await waitFor(() => {
      const current = client.getQueriesData<{ rows: typeof KIND_ROWS; failedCells?: string[] }>({ queryKey: selected });
      expect(current.some(([, data]) => data?.failedCells?.includes("s03") && data.rows.some((r) => r.kind === "subscription" && r.net_cents === 12000))).toBe(true);
    });
    expect(screen.getByText(/Partial data · s03 unavailable/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Export" })).toBeDisabled();
  });

  it("locks the Creator picker while a Cell's roster is missing, so no deselect can drop that Cell's Creators", async () => {
    const accounts = ["acc-1", "acc-2", "acc-3"].map((account_id, i) => ({
      account_id, platform: "onlyfans", cell: `s0${i + 2}`,
    }));
    get.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return { actor: "owner", grant_gen: 1, placement_gen: 1, accounts, cells: accounts.map((a) => a.cell) };
      if (path.startsWith("/admin/settings/applied")) return APPLIED;
      if (path.startsWith("/admin/stats/per-model")) {
        if (ctx?.cellId === "s03") throw new RelayError(500, { detail: "boom" });
        return { per_model: accounts.filter((a) => a.cell === ctx?.cellId)
          .map((a) => ({ ...CREATOR, account_id: a.account_id, display_name: a.account_id })) };
      }
      if (path.startsWith("/admin/stats/revenue")) return { rows: KIND_ROWS };
      return { rows: [] };
    });
    renderCard();
    await screen.findByRole("cell", { name: "acc-3" });
    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    const filters = screen.getByRole("group", { name: "Additional filters" });
    expect(within(filters).getByText(/Partial data · s03 unavailable/)).toBeTruthy();
    expect(within(filters).queryByRole("button", { name: /^Creator$/ })).toBeNull();
  });

  it("rejects 403/409 in multi-Creator revenueQuery and rejects when a selected Creator is missing from the Cell map", async () => {
    const mapAccounts = ["acc-1", "acc-2", "acc-3"].map((account_id, i) => ({
      account_id, platform: "onlyfans", cell: `s0${i + 2}`,
    }));
    let mode: "ok" | "forbid" | "drop" = "ok";
    get.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") {
        const active = mode === "drop" ? mapAccounts.filter((a) => a.account_id !== "acc-2") : mapAccounts;
        return { actor: "owner", grant_gen: mode === "drop" ? 2 : 1, placement_gen: 1, accounts: active, cells: active.map((a) => a.cell) };
      }
      if (path.startsWith("/admin/settings/applied")) return APPLIED;
      if (path.startsWith("/admin/stats/per-model")) {
        return { per_model: mapAccounts.filter((a) => a.cell === ctx?.cellId)
          .map((a) => ({ ...CREATOR, account_id: a.account_id, display_name: a.account_id })) };
      }
      if (path.startsWith("/admin/stats/revenue")) {
        const id = new URLSearchParams(path.split("?")[1]).get("account_id");
        if (id === "acc-2" && mode === "forbid") throw new RelayError(403, { error: "forbidden" });
        return { rows: id ? KIND_ROWS : [] };
      }
      return { rows: [] };
    });
    const { client } = renderCard();
    await screen.findByRole("cell", { name: "acc-3" });
    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    fireEvent.click(screen.getByRole("button", { name: /^Creator$/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: "acc-3" }));
    const selected = ["competitor", "revenue-kind", "acc-1,acc-2"];
    await waitFor(() => {
      const current = client.getQueriesData<{ rows: typeof KIND_ROWS }>({ queryKey: selected });
      expect(current.some(([, data]) => data?.rows.length)).toBe(true);
    });
    mode = "forbid";
    await act(async () => { await client.invalidateQueries({ queryKey: selected }); });
    await waitFor(() => {
      const states = client.getQueryCache().findAll({ queryKey: selected }).map((q) => q.state);
      expect(states.some((s) => s.status === "error" && (s.error as RelayError)?.status === 403)).toBe(true);
    });
    mode = "drop";
    forgetCellMap();
    await act(async () => { await client.invalidateQueries({ queryKey: selected }); });
    await waitFor(() => {
      const states = client.getQueryCache().findAll({ queryKey: selected }).map((q) => q.state);
      expect(states.some((s) => s.status === "error" && String(s.error).includes("Selected Creator missing from Cell map"))).toBe(true);
    });
  });
});
