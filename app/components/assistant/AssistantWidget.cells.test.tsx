import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const {
  relayPost, relayGet, relayFile, saveBlob, scope, employee, roster, signedIn, cellsState,
} = vi.hoisted(() => ({
  relayPost: vi.fn(),
  relayGet: vi.fn(),
  relayFile: vi.fn(),
  saveBlob: vi.fn(),
  scope: { accountId: null as string | null },
  employee: { current: { id: 7 } as { id: number } | null },
  roster: {
    list: [
      { id: "1001", nickname: "Ava", has_session: true, is_active: true },
      { id: "1002", nickname: "Bea", has_session: true, is_active: true },
    ],
  },
  signedIn: { user: { username: "owner", user_id: "u1" } },
  cellsState: {
    on: true,
    control: "s01" as string | null,
    cells: ["s02", "s03"],
    placement: { "1001": "s02", "1002": "s03" } as Record<string, string>,
  },
}));

vi.mock("@/lib/cellFlag", () => ({
  cellMode: () => cellsState.on,
}));

vi.mock("@/lib/cellMap", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/cellMap")>();
  const { relaysOf } = await import("@/lib/cellRelays");
  const currentMap = () => ({
    generation: 1,
    actor: "u1",
    grant_gen: 1,
    placement_gen: 1,
    control: cellsState.control,
    cells: cellsState.cells,
    intake: null,
    accounts: Object.entries(cellsState.placement).map(([account_id, cell]) => ({
      platform: "onlyfans" as const,
      account_id,
      cell,
      state: "active" as const,
      needs_relogin: false,
      disconnected: false,
      send_permit: true,
    })),
  });
  return {
    ...actual,
    controlCell: async () => (cellsState.on ? cellsState.control : null),
    loadCellMap: async () => currentMap(),
    perRelay: async <T,>(read: (cellId: string | null) => Promise<T>) => {
      const m = cellsState.on ? currentMap() : null;
      const list = m ? relaysOf(m) : [null];
      const settled = await Promise.allSettled(list.map((c) => read(c)));
      return settled.map((s, i) => {
        const cell = list[i];
        const control = cell === (m?.control ?? null);
        return s.status === "fulfilled" ? { cell, control, ok: true as const, value: s.value } : { cell, control, ok: false as const, error: s.reason };
      });
    },
  };
});

vi.mock("@/lib/relay", () => {
  class RelayError extends Error {
    status: number;
    body: unknown;
    constructor(status: number, body: unknown, message?: string) {
      super(message || `relay ${status}`);
      this.status = status;
      this.body = body;
    }
  }
  return {
    RelayError,
    relay: {
      post: (...a: unknown[]) => relayPost(...a),
      get: (...a: unknown[]) => relayGet(...a),
      put: vi.fn(),
    },
    relayFile: (...a: unknown[]) => relayFile(...a),
  };
});

vi.mock("@/lib/saveFile", () => ({ saveBlob: (...a: unknown[]) => saveBlob(...a) }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("next/link", () => ({
  default: ({ children, ...rest }: { href: string; children: React.ReactNode }) => <a {...rest}>{children}</a>,
}));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => scope }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => employee }));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ data: { accounts: roster.list }, isSuccess: true, dataUpdatedAt: 1 }),
}));
vi.mock("@/contexts/UserContext", () => ({ useOptionalUser: () => ({ user: signedIn.user }) }));

import { renderWithProviders } from "@/test-utils";
import { PageCreatorProvider, usePageCreator } from "@/contexts/PageCreatorContext";
import { AssistantProvider } from "./AssistantProvider";
import { AssistantWidget } from "./AssistantWidget";

function ScopedPage() {
  usePageCreator(scope.accountId);
  return null;
}

async function openPanel() {
  renderWithProviders(<PageCreatorProvider><AssistantProvider><AssistantWidget /><ScopedPage /></AssistantProvider></PageCreatorProvider>);
  await userEvent.click(await screen.findByRole("button", { name: "Help assistant" }));
  await screen.findByRole("button", { name: "Close help" });
}

beforeEach(() => {
  relayPost.mockReset();
  relayGet.mockReset();
  relayFile.mockReset();
  saveBlob.mockReset().mockResolvedValue(undefined);
  scope.accountId = null;
  cellsState.on = true;
  cellsState.control = "s01";
  cellsState.cells = ["s02", "s03"];
  cellsState.placement = { "1001": "s02", "1002": "s03" };
  window.localStorage.clear();
  relayGet.mockImplementation((path: string, ctx?: { cellId?: string }) => {
    if (path.startsWith("/admin/assistant/history")) {
      if (ctx?.cellId === "s01") {
        return Promise.resolve({ turns: [{ id: 1, ts: "2026-12-10T10:00:00Z", question: "general q", answer: "general a", error: null, account_id: null, thread_id: "th-1" }] });
      }
      if (ctx?.cellId === "s02") {
        return Promise.resolve({ turns: [{ id: 1, ts: "2026-12-11T10:00:00Z", question: "ava q", answer: "ava a", error: null, account_id: "1001", thread_id: "th-2" }] });
      }
      return Promise.resolve({ turns: [{ id: 1, ts: "2026-12-12T10:00:00Z", question: "bea q", answer: "bea a", error: null, account_id: "1002", thread_id: "th-3" }] });
    }
    return Promise.resolve({ count: 0, since_hours: 24, list: [] });
  });
});

afterEach(() => cleanup());

describe("AssistantWidget in Cells mode", () => {
  it("loads history across Control and all data Cells", async () => {
    await openPanel();
    const earlier = await screen.findByRole("button", { name: /^Earlier conversations\s*3 conversations/ });
    const historyCtxs = relayGet.mock.calls.filter(([p]) => String(p).startsWith("/admin/assistant/history")).map(([, ctx]) => ctx);
    expect(historyCtxs).toEqual([{ cellId: "s01" }, { cellId: "s02" }, { cellId: "s03" }]);
    await userEvent.click(earlier);
    expect(await screen.findByText("general q")).toBeTruthy();
    expect(screen.getByText("ava q")).toBeTruthy();
    expect(screen.getByText("bea q")).toBeTruthy();
  });

  it("routes General ask (accountId: null) to Control Cell", async () => {
    relayPost.mockResolvedValue({ answer: "General answer.", error: null, id: 5 });
    await openPanel();
    await userEvent.type(screen.getByPlaceholderText("Ask a question…"), "how do shifts work?");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/assistant/ask",
      { question: "how do shifts work?", thread_id: expect.any(String) },
      { accountId: null, employeeId: 7, cellId: "s01" },
    ));
  });

  it("routes General draft to Control Cell and single-Creator report export to its Cell", async () => {
    relayPost.mockResolvedValue({
      id: "d1", flow: "report_export", account_id: null, summary: "",
      slots: {
        recipe: { dataset: "sales", window: { from: "2026-12-01", to: "2026-12-02" }, creators: ["1001"] },
        format: "csv", window: { from: "2026-12-01", to: "2026-12-02", tz: "UTC" },
        labels: { dataset: "Sales", about: "", creators: ["Ava"], all_creators: 2, employees: null, kinds: [], order: "", limit: null },
        columns: ["Creator", "Total"], filename: "sales.csv",
      },
      assumptions: [], unresolved: [], answer: "", error: null,
    });
    await openPanel();
    await userEvent.click(await screen.findByRole("button", { name: /Do it for me\s*Opens the page and fills it in/ }));
    await userEvent.type(screen.getByPlaceholderText("What should I set up?"), "export sales for Ava");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/assistant/draft",
      { request: "export sales for Ava", thread_id: expect.any(String) },
      { accountId: null, employeeId: 7, cellId: "s01" },
    ));

    relayFile.mockResolvedValue({ blob: new Blob(["x"]), name: "sales.csv" });
    await userEvent.click(within(await screen.findByTestId("do-export-plan")).getByRole("button", { name: "Download" }));
    await waitFor(() => expect(relayFile).toHaveBeenCalledWith(
      "/admin/reports/run",
      { employeeId: 7, accountId: "1001" },
      { recipe: { dataset: "sales", window: { from: "2026-12-01", to: "2026-12-02" }, creators: ["1001"] }, format: "csv" },
    ));
  });

  it("sends multi-Cell report exports to Control, which merges the Cells", async () => {
    relayPost.mockResolvedValue({
      id: "d2", flow: "report_export", account_id: null, summary: "",
      slots: {
        recipe: { dataset: "sales", window: { from: "2026-12-01", to: "2026-12-02" }, creators: [] },
        format: "csv", window: { from: "2026-12-01", to: "2026-12-02", tz: "UTC" },
        labels: { dataset: "Sales", about: "", creators: [], all_creators: 2, employees: null, kinds: [], order: "", limit: null },
        columns: ["Creator", "Total"], filename: "sales.csv",
      },
      assumptions: [], unresolved: [], answer: "", error: null,
    });
    relayFile.mockResolvedValue({ blob: new Blob(["x"]), name: "sales.csv" });
    await openPanel();
    await userEvent.click(await screen.findByRole("button", { name: /Do it for me\s*Opens the page and fills it in/ }));
    await userEvent.type(screen.getByPlaceholderText("What should I set up?"), "export all sales");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    await userEvent.click(within(await screen.findByTestId("do-export-plan")).getByRole("button", { name: "Download" }));
    await waitFor(() => expect(relayFile).toHaveBeenCalledWith(
      "/admin/reports/run",
      { employeeId: 7, cellId: "s01" },
      { recipe: { dataset: "sales", window: { from: "2026-12-01", to: "2026-12-02" }, creators: [] }, format: "csv" },
    ));
  });
});
