import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";

const { relayGet } = vi.hoisted(() => ({ relayGet: vi.fn() }));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: relayGet, post: vi.fn() },
}));

import { type FanInsights, useFanInsights } from "@/hooks/useFanInsights";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import type { CellMap } from "@/lib/cellInbox";
import { forgetCellMap } from "@/lib/cellMap";
import { makeTestQueryClient } from "@/test-utils";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "a", cell: "s02" }, { platform: "onlyfans", account_id: "b", cell: "s03" }],
};
const LOCAL: FanInsights = {
  spending_power: { label: "Insufficient Data", spend_30d_cents: 6000, population: 2 },
  chargeback_risk: { label: "Low", pct: 0, paid_cents: 6000, reversed_cents: 0, currency: "USD" },
  ppv_recent: { count: 0, bought: 0, buy_rate_pct: null, highest_cents: null, lowest_cents: null, currency: "USD" },
};
const PARTS: Record<string, object> = {
  s02: { spend_30d_cents: 6000, held: true, population: 2, has_history: true, paid_cents: 6000, reversed_cents: 0 },
  s03: { spend_30d_cents: 8000, held: true, population: 2, has_history: true, paid_cents: 8500, reversed_cents: 500 },
};

function cellsOn(on: boolean) {
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  if (on) {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
  }
  resetCellFlagForTests();
}

afterEach(() => { cleanup(); cellsOn(false); forgetCellMap(); relayGet.mockReset(); });

function serve(down?: string) {
  relayGet.mockImplementation((path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return Promise.resolve(MAP);
    if (path.endsWith("/insights")) return Promise.resolve(LOCAL);
    if (ctx?.cellId === down) return Promise.reject(new TypeError("Failed to fetch"));
    return Promise.resolve(PARTS[ctx!.cellId!]);
  });
}

function mount() {
  const client = makeTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return renderHook(() => useFanInsights("a", 1001), { wrapper });
}

const paths = () => relayGet.mock.calls.map(([p]) => p as string);

describe("useFanInsights", () => {
  it("Box: one drawer read, no Cell fill", async () => {
    serve();
    const { result } = mount();
    await waitFor(() => expect(result.current.data).toEqual(LOCAL));
    await new Promise((r) => setTimeout(r, 0));
    expect(paths()).toEqual(["/admin/fans/a/1001/insights"]);
  });

  it("Cell mode: local first, then every Cell's numbers", async () => {
    cellsOn(true);
    serve();
    const { result } = mount();
    await waitFor(() => expect(result.current.data?.spending_power.spend_30d_cents).toBe(14000));
    expect(paths()[0]).toBe("/admin/fans/a/1001/insights");
    expect(result.current.data?.spending_power.population).toBe(3);
    expect(result.current.data?.chargeback_risk).toMatchObject({ paid_cents: 14500, reversed_cents: 500, pct: 3.4 });
  });

  it("Cell mode: a Fansly fan asks every Cell for Fansly only", async () => {
    cellsOn(true);
    serve();
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string, ctx?: { cellId?: string }) =>
      path.endsWith("/insights") ? Promise.resolve({ ...LOCAL, platform: "fansly" }) : base(path, ctx));
    const { result } = mount();
    await waitFor(() => expect(result.current.data?.spending_power.spend_30d_cents).toBe(14000));
    const asks = paths().filter((p) => p.startsWith("/admin/fan-insights/"));
    expect(asks.length).toBe(2);
    expect(asks.every((p) => p.includes("&platform=fansly"))).toBe(true);
  });

  it("Cell mode, one Cell down: local numbers flagged partial, no error", async () => {
    cellsOn(true);
    serve("s03");
    const { result } = mount();
    await waitFor(() => expect(result.current.data?.failedCells).toEqual(["s03"]));
    expect(result.current.data?.spending_power).toEqual(LOCAL.spending_power);
    expect(result.current.data?.chargeback_risk).toEqual(LOCAL.chargeback_risk);
  });
});
