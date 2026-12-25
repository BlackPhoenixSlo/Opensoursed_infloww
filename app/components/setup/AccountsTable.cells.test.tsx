import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

beforeEach(() => setCellQuietMsForTests(0));

const site = vi.hoisted(() => ({ key: "onlyfans" }));
vi.mock("@/lib/relay", async (original) => ({
  ...await original<typeof import("@/lib/relay")>(),
  relay: { get: vi.fn(), delete: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn() },
}));
vi.mock("@/hooks/useAccounts", async (original) => ({
  ...await original<typeof import("@/hooks/useAccounts")>(),
  useAccounts: () => ({ data: { accounts: [{ id: "20", platform: site.key, nickname: "Nova Down" }] } }),
}));

import AccountsTable from "@/components/setup/AccountsTable";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap, setCellQuietMsForTests } from "@/lib/cellMap";
import { CELL_QUIET_MS } from "@/lib/cellUpdating";
import { relay, RelayError } from "@/lib/relay";

const get = vi.mocked(relay.get);
const map = () => ({
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: site.key, account_id: "20", cell: "s03" }],
});
let s03Down = true;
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
  site.key = "onlyfans";
  vi.stubGlobal("fetch", livez((cell) => cell !== "s03" || !s03Down));
  get.mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return map();
    if (ctx?.cellId === "s03" && s03Down) throw new RelayError(502, null, "HTTP 502");
    if (path === "/admin/accounts") {
      const id = ctx?.cellId === "s02" ? "10" : "20";
      return { accounts: [{ id, platform: id === "10" ? "onlyfans" : site.key, nickname: id === "10" ? "Nova Up" : "Nova Down", has_session: true, is_active: true }],
        active_account_id: null };
    }
    if (path === "/admin/proxies") return { proxies: [], accounts: [] };
    if (path.startsWith("/health")) return { ok: true, accounts: [] };
    return {};
  }) as typeof relay.get);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); forgetCellMap(); meta.remove(); resetCellFlagForTests(); get.mockReset(); });

it.each(["onlyfans", "fansly", "fanvue", "privacy"])("GET /admin/accounts with Cell s03 down: its %s Creator stays a grey 'Cell down' row; Retry brings it back", async (key) => {
  site.key = key;
  const { container } = render(<AccountsTable />, { wrapper });
  await waitFor(() => expect(container.querySelector('tr[data-cell-down="20"]')).not.toBeNull());
  const row = container.querySelector('tr[data-cell-down="20"]') as HTMLElement;
  expect(row).toHaveClass("opacity-60");
  expect(within(row).getByText("Cell down")).toBeInTheDocument();
  expect(within(row).queryByText(/proxy unreachable/)).toBeNull();
  expect(container.querySelector('tr[data-cell-down="10"]')).toBeNull();
  const note = screen.getByRole("status");
  expect(note).toHaveAttribute("data-cells-down", "s03");
  expect(note).toHaveTextContent("Cell s03: Cell down");
  expect(note).toHaveTextContent("Nova Down · updating, sends wait");
  s03Down = false;
  await act(async () => { fireEvent.click(within(note).getByRole("button", { name: "Retry" })); });
  await waitFor(() => expect(container.querySelector("[data-cell-down]")).toBeNull());
  expect(screen.queryByText("Cell s03: Cell down")).toBeNull();
  await waitFor(() => expect(screen.getAllByText("Nova Down").length).toBeGreaterThan(0));
});

it("cold load during the 37 s quiet window shows Pending connection instead of false Not connected / proxy unreachable", async () => {
  setCellQuietMsForTests(CELL_QUIET_MS);
  const { container } = render(<AccountsTable />, { wrapper });
  await waitFor(() => expect(screen.getAllByText("20").length).toBeGreaterThan(0));
  const row = screen.getAllByText("20")[0].closest("tr") as HTMLElement;
  expect(within(row).getByText("Pending connection")).toBeInTheDocument();
  expect(within(row).queryByText("Not connected")).toBeNull();
  expect(within(row).queryByText(/proxy unreachable/)).toBeNull();
  expect(container.querySelector("[data-cells-down]")).toBeNull();
});
