import { afterEach, beforeEach, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn() } };
});
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));

import DashboardHeader, { DashboardPeriodProvider, EmployeeSalesCard } from "@/components/home/DashboardHeader";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { relay, RelayError } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const get = relay.get as unknown as Mock;
const MAP = { actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "onlyfans", account_id: "20", cell: "s03" }] };
const APPLIED = { preferences: { tz: null, report_tz: "UTC", week_start: "monday" } };

function cellsAnswer(fails: (path: string) => boolean) {
  get.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return MAP;
    if (path.startsWith("/admin/settings/applied")) return APPLIED;
    if (ctx?.cellId === "s03" && fails(path)) throw new RelayError(500, { detail: "boom" });
    if (path.startsWith("/admin/stats/per-employee")) return { employees: [], series: [], attribution_fallback: null };
    if (path.startsWith("/admin/stats/referrals")) return { rows: [], unavailable: [] };
    return { rows: [{ day: null, kind: "tip", total_cents: 1250, count: 1, net_cents: 1000 }] };
  });
}

let meta: HTMLMetaElement;
beforeEach(() => {
  meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
});
afterEach(() => {
  cleanup();
  get.mockReset();
  meta.remove();
  resetCellFlagForTests();
  forgetCellMap();
});

it("Employee sales: one Cell answering 500 labels the card partial, naming the Cell", async () => {
  cellsAnswer((p) => p.startsWith("/admin/stats/per-employee"));
  renderWithProviders(<DashboardPeriodProvider><EmployeeSalesCard /></DashboardPeriodProvider>);
  const card = document.querySelector<HTMLElement>('[data-control="employeeSales"]')!;
  expect(await within(card).findByText(/Partial data · s03 unavailable/)).toBeTruthy();
});

it.each([[false], [true]])("Total: one Cell answering 500 to the revenue read (reversed: %s) labels the total partial", async (reversed) => {
  cellsAnswer((p) => p.startsWith("/admin/stats/revenue") && p.includes("status=reversed") === reversed);
  renderWithProviders(<DashboardPeriodProvider><DashboardHeader /></DashboardPeriodProvider>);
  expect(await screen.findByText(/Partial data · s03 unavailable/)).toBeTruthy();
});

it.each([
  ["nothing counted", [], "Not counted yet", "2 recent sales seen, amount not known yet"],
  ["some counted", [{ day: null, kind: "tip", total_cents: 1250, count: 1, net_cents: 1000 }], "10", "2 more recent sales seen, amount not known yet"],
])("Total: a Creator's uncounted sales on one Cell mark the agency total (%s)", async (_name, rows, figure, line) => {
  const seen = { state: "read", as_of: new Date().toISOString(), events: 2, reasons: { unknown_amount: 2 } };
  get.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return MAP;
    if (path.startsWith("/admin/settings/applied")) return APPLIED;
    if (path.startsWith("/admin/stats/referrals")) return { rows: [], unavailable: [] };
    if (path.includes("status=reversed")) return { rows: [] };
    return ctx?.cellId === "s03" ? { rows: [], uncounted: { "20": seen } } : { rows };
  });
  renderWithProviders(<DashboardPeriodProvider><DashboardHeader /></DashboardPeriodProvider>);
  const total = document.querySelector<HTMLElement>('[data-control="total"]')!;
  expect(await within(total).findByText(line)).toBeTruthy();
  expect(within(total).getByText(figure)).toBeTruthy();
});
