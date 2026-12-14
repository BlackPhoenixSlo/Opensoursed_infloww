import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

beforeEach(() => setCellQuietMsForTests(0));

vi.mock("@/lib/relay", async (original) => ({
  ...await original<typeof import("@/lib/relay")>(),
  relay: { get: vi.fn(), delete: vi.fn(), post: vi.fn() },
}));
vi.mock("@/hooks/useAccounts", async (original) => ({
  ...await original<typeof import("@/hooks/useAccounts")>(),
  useAccounts: () => ({ data: { accounts: [{ id: "20", platform: "onlyfans", nickname: "Nova Down" }] } }),
}));

import ProxiesTable from "@/components/setup/ProxiesTable";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap, setCellQuietMsForTests } from "@/lib/cellMap";
import { CELL_QUIET_MS } from "@/lib/cellUpdating";
import { relay, RelayError } from "@/lib/relay";

const get = vi.mocked(relay.get);
const MAP = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "onlyfans", account_id: "20", cell: "s03" }],
};
const proxy = (label: string, id: string) => ({ label, scheme: "http", host: "127.0.0.1", port: 9, assigned_account_ids: [id] });
let s03Down = true;
let withPool = false;
let client: QueryClient;
let meta: HTMLMetaElement;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

const livez = (ready: (cell: string) => boolean) => vi.fn(async (url: string) => {
  const cell = new URL(url, "http://x").searchParams.get("cell") ?? "";
  return Response.json({ cell, ready: ready(cell) });
});

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  s03Down = true;
  withPool = false;
  vi.stubGlobal("fetch", livez((cell) => cell !== "s03" || !s03Down));
  get.mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return MAP;
    if (ctx?.cellId === "s03" && s03Down) throw new RelayError(502, null, "HTTP 502");
    if (path === "/admin/proxies") return {
      proxies: [ctx?.cellId === "s02" ? proxy("own-s02", withPool ? "90" : "10") : proxy("own-s03", withPool ? "91" : "20")],
      accounts: withPool ? [{ id: ctx?.cellId === "s02" ? "10" : "20", nickname: `Nova ${ctx?.cellId}`, has_session: true }] : [],
      ...(withPool ? { pool: { size: 1, bad: 0, account_ids: [ctx?.cellId === "s02" ? "10" : "20"],
        proxies: [{ slot: 1, health: { state: "healthy", down: false }, ttfb_ms: null, creators: 1,
          account_ids: [ctx?.cellId === "s02" ? "10" : "20"] }] } } : {}),
    };
    return {};
  }) as typeof relay.get);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); forgetCellMap(); meta.remove(); resetCellFlagForTests(); get.mockReset(); });

it("GET /admin/proxies with Cell s03 down: the list shows the other Cells, names s03's Creators 'Cell down', Retry restores", async () => {
  render(<ProxiesTable />, { wrapper });
  await waitFor(() => expect(screen.getByText("own-s02")).toBeInTheDocument());
  expect(screen.queryByText("own-s03")).toBeNull();
  const note = screen.getByRole("status");
  expect(note).toHaveTextContent("Totals exclude Cell s03 (Cell down)");
  expect(within(note).getByText("Nova Down · updating, sends wait")).toHaveAttribute("data-cell-down", "20");
  s03Down = false;
  await act(async () => { fireEvent.click(within(note).getByRole("button", { name: "Retry" })); });
  await waitFor(() => expect(screen.getByText("own-s03")).toBeInTheDocument());
  expect(screen.queryByRole("status")).toBeNull();
});

it("pool slots repeat per Cell: slot 1 on s02 and on s03 render as two Cell-qualified rows", async () => {
  s03Down = false;
  withPool = true;
  render(<ProxiesTable />, { wrapper });
  const pool = await screen.findByRole("table", { name: "Inflowwww pool" });
  expect(within(pool).getByText("s02 slot 1")).toBeInTheDocument();
  expect(within(pool).getByText("s03 slot 1")).toBeInTheDocument();
  const egress = screen.getByRole("table", { name: "Creator egress" });
  expect(within(egress).getByText("Inflowwww pool · s02 slot 1")).toBeInTheDocument();
  expect(within(egress).getByText("Inflowwww pool · s03 slot 1")).toBeInTheDocument();
});

it("quiet outage: cold load discloses pending proxies and warm refetch keeps prior Cell rows", async () => {
  setCellQuietMsForTests(CELL_QUIET_MS);
  render(<ProxiesTable />, { wrapper });
  await waitFor(() => expect(screen.getByText("own-s02")).toBeInTheDocument());
  expect(screen.getByText("Loading remaining proxies…")).toBeInTheDocument();
  expect(screen.queryByText(/Totals exclude/)).toBeNull();

  cleanup();
  forgetCellMap();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  s03Down = false;
  render(<ProxiesTable />, { wrapper });
  await waitFor(() => expect(screen.getByText("own-s03")).toBeInTheDocument());
  s03Down = true;
  await act(async () => { await client.invalidateQueries({ queryKey: ["proxies"] }); });
  await waitFor(() => expect(screen.getByText("own-s03")).toBeInTheDocument());
  expect(screen.queryByText("Loading remaining proxies…")).toBeNull();
});

it("all-quiet cold load shows pending proxies instead of a raw 502 error", async () => {
  setCellQuietMsForTests(CELL_QUIET_MS);
  get.mockImplementation((async (path: string) => {
    if (path === "/auth/cells") return MAP;
    throw new RelayError(502, null, "HTTP 502");
  }) as typeof relay.get);
  render(<ProxiesTable />, { wrapper });
  await waitFor(() => expect(screen.getByText("Loading remaining proxies…")).toBeInTheDocument());
  expect(screen.queryByText(/HTTP 502/)).toBeNull();
});
