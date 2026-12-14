import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test-utils";

const NOW = Date.parse("2026-12-14T12:00:00Z");
const group = (over: Partial<import("@/components/settings/ErrorsSection").ErrorGroup>) => ({
  fingerprint: "f1", source: "server", kind: "KeyError", frame: "inbox.py:read", message: "read failed",
  count: 3, first_seen: "2026-12-10T08:00:00Z", last_seen: "2026-12-14T11:00:00Z", sample: "inbox.py:12 read\nKeyError: read failed",
  ...over,
});
const LIST = [
  group({}),
  group({ fingerprint: "f2", source: "browser", kind: "TypeError", message: "x is undefined", count: 7,
          first_seen: "2026-12-14T09:00:00Z", last_seen: "2026-12-14T11:55:00Z", sample: null }),
  group({ fingerprint: "f3", source: "log", kind: "ERROR", message: "old one", count: 1,
          first_seen: "2026-12-01T00:00:00Z", last_seen: "2026-12-02T00:00:00Z" }),
];

let cells: (string | null)[] = [null];
const get = vi.fn((_path: string, opts?: { cellId?: string | null }) =>
  opts?.cellId === "c2" ? Promise.reject(new Error("down")) : Promise.resolve({ list: LIST }));
vi.mock("@/lib/relay", () => ({ relay: { get: (p: string, o?: { cellId?: string | null }) => get(p, o) } }));
vi.mock("@/lib/cellMap", () => ({
  perRelay: async (read: (cell: string | null) => Promise<unknown>) =>
    (await Promise.allSettled(cells.map(read))).map((s, i) => (s.status === "fulfilled"
      ? { cell: cells[i], control: false, ok: true, value: s.value }
      : { cell: cells[i], control: false, ok: false, error: s.reason })),
}));

import ErrorsSection, { byLastSeen, isNew } from "@/components/settings/ErrorsSection";

beforeEach(() => {
  get.mockClear();
  cells = [null];
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});
afterEach(() => vi.useRealTimers());

describe("ErrorsSection", () => {
  it("sorts newest last seen first and marks groups first seen in the last 24 h", () => {
    expect(byLastSeen(LIST).map((g) => g.fingerprint)).toEqual(["f2", "f1", "f3"]);
    expect(LIST.map((g) => isNew(g, NOW))).toEqual([false, true, false]);
  });

  it("lists kind, message, count and times, newest first, with a new marker", async () => {
    renderWithProviders(<ErrorsSection />);
    const table = await screen.findByRole("table", { name: "Errors" });
    expect(get).toHaveBeenCalledWith("/admin/errors/groups", { cellId: null });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getByRole("button").textContent)).toEqual(["newx is undefined", "read failed", "old one"]);
    expect(within(rows[0]).getByText("browser")).toBeInTheDocument();
    expect(within(rows[0]).getByText("TypeError")).toBeInTheDocument();
    expect(within(rows[0]).getByText("7")).toBeInTheDocument();
    expect(within(rows[0]).getByText("5 min ago")).toBeInTheDocument();
    expect(within(rows[0]).getByText("3 h ago")).toBeInTheDocument();
    expect(within(rows[1]).queryByText("new")).toBeNull();
  });

  it("tapping a row shows its sample, tapping again hides it", async () => {
    renderWithProviders(<ErrorsSection />);
    const table = await screen.findByRole("table", { name: "Errors" });
    const row = within(table).getByText("read failed").closest("tr")!;
    fireEvent.click(row);
    expect(within(table).getByTestId("error-sample")).toHaveTextContent("KeyError: read failed");
    expect(within(row).getByRole("button")).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(within(row).getByRole("button"));
    expect(within(table).queryByTestId("error-sample")).toBeNull();
    fireEvent.click(within(table).getByText("x is undefined"));
    expect(within(table).getByTestId("error-sample")).toHaveTextContent("No sample kept.");
  });

  it("shows one block per Cell and names a Cell that did not answer", async () => {
    cells = ["c1", "c2", "c3"];
    renderWithProviders(<ErrorsSection />);
    expect(await screen.findByTestId("errors-cell-c1")).toBeInTheDocument();
    expect(screen.getByTestId("errors-cell-c3")).toBeInTheDocument();
    expect(screen.queryByTestId("errors-cell-c2")).toBeNull();
    expect(screen.getByTestId("missing-cells")).toHaveTextContent("Cell c2");
  });
});
