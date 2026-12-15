import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

const { cellsState, exportCsvAcrossCells, ifAlert } = vi.hoisted(() => ({
  cellsState: { on: false },
  exportCsvAcrossCells: vi.fn(),
  ifAlert: vi.fn(),
}));

let denied: string[] | undefined;
vi.mock("@/lib/appliedSettings", () => ({
  useAppliedSettings: () => ({ data: { permissions: { denied_actions: denied } } }),
}));
vi.mock("@/lib/cellFlag", () => ({
  cellMode: () => cellsState.on,
}));
vi.mock("@/lib/cellCsvExport", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/cellCsvExport")>().catch(() => ({
    hasCsvAccountParam: (q: string) => {
      const p = new URLSearchParams(q.startsWith("?") ? q.slice(1) : q);
      return !!(p.get("account_id") || p.get("account"));
    },
  }));
  return {
    ...actual,
    exportCsvAcrossCells: (...a: unknown[]) => exportCsvAcrossCells(...a),
  };
});
vi.mock("@/components/ui/ifConfirm", () => ({
  ifAlert: (...a: unknown[]) => ifAlert(...a),
}));

import CsvExportButton from "@/components/messages/CsvExportButton";

const renderButton = (query = "format=csv") => render(<CsvExportButton path="/admin/stats/sales-records" query={query} />);

beforeEach(() => {
  denied = undefined;
  cellsState.on = false;
  exportCsvAcrossCells.mockReset().mockResolvedValue({ missing: [] });
  ifAlert.mockReset().mockResolvedValue(undefined);
});

afterEach(() => cleanup());

describe("CsvExportButton", () => {
  it("shows for a session with nothing denied, or with only another action denied", () => {
    denied = undefined;
    renderButton();
    expect(screen.getByRole("button", { name: /Export CSV/ })).toBeInTheDocument();
    denied = ["/messages-pro#unsend"];
    renderButton();
    expect(screen.getAllByRole("button", { name: /Export CSV/ })).toHaveLength(2);
  });

  it("is hidden once the role denies Export CSV under any page, as the Relay refuses it", () => {
    denied = ["/messages-pro#export"];
    renderButton();
    expect(screen.queryByRole("button", { name: /Export CSV/ })).toBeNull();
  });

  it("keeps its label while the download click is debounced", () => {
    denied = undefined;
    renderButton();
    const button = screen.getByRole("button", { name: "Export CSV" });
    fireEvent.click(button);
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("Export CSV");
    expect(screen.queryByText("Starting…")).toBeNull();
  });

  it("in Cells mode without account_id, fans out via exportCsvAcrossCells instead of native anchor", async () => {
    cellsState.on = true;
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    try {
      renderButton("format=csv&from=2026-12-01");
      fireEvent.click(screen.getByRole("button", { name: "Export CSV" }));
      await waitFor(() => expect(exportCsvAcrossCells).toHaveBeenCalledWith("/admin/stats/sales-records", "format=csv&from=2026-12-01"));
      expect(anchorClick).not.toHaveBeenCalled();
    } finally {
      anchorClick.mockRestore();
    }
  });

  it("in Cells mode with account_id, keeps native anchor download", () => {
    cellsState.on = true;
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    try {
      renderButton("account_id=1001&format=csv");
      fireEvent.click(screen.getByRole("button", { name: "Export CSV" }));
      expect(anchorClick).toHaveBeenCalledTimes(1);
      expect(exportCsvAcrossCells).not.toHaveBeenCalled();
    } finally {
      anchorClick.mockRestore();
    }
  });
});
