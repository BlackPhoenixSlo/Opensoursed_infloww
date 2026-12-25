import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

const { cellsState, controlCell, currentCellMap, refreshCellMap } = vi.hoisted(() => ({
  cellsState: { on: true },
  controlCell: vi.fn(),
  currentCellMap: vi.fn(),
  refreshCellMap: vi.fn(),
}));

vi.mock("@/lib/cellFlag", () => ({
  cellMode: () => cellsState.on,
}));

vi.mock("@/lib/cellMap", () => ({
  controlCell: () => controlCell(),
  currentCellMap: () => currentCellMap(),
  refreshCellMap: (...args: unknown[]) => refreshCellMap(...args),
  onCellMap: () => () => {},
}));

vi.mock("@/hooks/useSavedReplies", () => ({
  useImportSavedReplies: () => ({
    data: undefined,
    isPending: false,
    isError: false,
    error: null,
    reset: vi.fn(),
    mutate: vi.fn(),
  }),
  useCopySavedReplies: () => ({}),
}));

import { ExcelImportDialog } from "./ScriptsImportDialogs";
import { templateHrefFor, templateLinkInit, templateLinkReducer } from "./excelTemplateLink";

beforeEach(() => {
  cellsState.on = true;
  controlCell.mockReset().mockResolvedValue("s01");
  currentCellMap.mockReset().mockReturnValue(null);
  refreshCellMap.mockReset().mockResolvedValue({ control: "s01" });
});

afterEach(() => cleanup());

describe("ExcelImportDialog template link in Cells mode", () => {
  it("hides broken bare link until controlCell resolves, then routes via ?cell=<controlCell>", async () => {
    let resolveCell!: (v: string | null) => void;
    controlCell.mockImplementationOnce(() => new Promise<string | null>((r) => { resolveCell = r; }));
    render(<ExcelImportDialog accountId={null} onClose={vi.fn()} />);
    expect(screen.queryByRole("link", { name: /Script templates\.xlsx/ })).toBeNull();
    expect(screen.getByText(/Preparing template link/)).toBeInTheDocument();
    resolveCell("s01");
    await waitFor(() => expect(screen.getByRole("link", { name: /Script templates\.xlsx/ }))
      .toHaveAttribute("href", "/admin/saved-replies/import-template?cell=s01"));
    expect(controlCell).toHaveBeenCalledTimes(1);
  });

  it("uses cached currentCellMap control synchronously without waiting on controlCell", () => {
    currentCellMap.mockReturnValue({ control: "s01" });
    render(<ExcelImportDialog accountId={null} onClose={vi.fn()} />);
    expect(screen.getByRole("link", { name: /Script templates\.xlsx/ }))
      .toHaveAttribute("href", "/admin/saved-replies/import-template?cell=s01");
    expect(controlCell).not.toHaveBeenCalled();
  });

  it("exposes Retry instead of broken bare href when controlCell fails, and forces refreshCellMap on retry", async () => {
    controlCell.mockRejectedValueOnce(new Error("down"));
    refreshCellMap.mockResolvedValueOnce({ control: "s01" });
    render(<ExcelImportDialog accountId={null} onClose={vi.fn()} />);
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(screen.queryByRole("link", { name: /Script templates\.xlsx/ })).toBeNull();
    fireEvent.click(retry);
    await waitFor(() => expect(screen.getByRole("link", { name: /Script templates\.xlsx/ }))
      .toHaveAttribute("href", "/admin/saved-replies/import-template?cell=s01"));
    expect(controlCell).toHaveBeenCalledTimes(1);
    expect(refreshCellMap).toHaveBeenCalledWith(true);
  });

  it("uses ?account_id when a Creator is selected without calling controlCell", () => {
    render(<ExcelImportDialog accountId="1001" onClose={vi.fn()} />);
    expect(screen.getByRole("link", { name: /Script templates\.xlsx/ }))
      .toHaveAttribute("href", "/admin/saved-replies/import-template?account_id=1001");
    expect(controlCell).not.toHaveBeenCalled();
  });

  it("keeps bare template path when Cells mode is off", () => {
    cellsState.on = false;
    render(<ExcelImportDialog accountId={null} onClose={vi.fn()} />);
    expect(screen.getByRole("link", { name: /Script templates\.xlsx/ }))
      .toHaveAttribute("href", "/admin/saved-replies/import-template");
    expect(controlCell).not.toHaveBeenCalled();
  });

  it("templateLinkReducer transitions loading, ready, error, and retry cleanly", () => {
    const init = templateLinkInit(null);
    expect(templateHrefFor("/t", true, null, init)).toBeNull();
    const ok = templateLinkReducer(init, { type: "resolved", cell: "s01" });
    expect(templateHrefFor("/t", true, null, ok)).toBe("/t?cell=s01");
    const empty = templateLinkReducer(init, { type: "resolved", cell: null });
    expect(empty.status).toBe("error");
    expect(templateHrefFor("/t", true, null, empty)).toBeNull();
    const retried = templateLinkReducer(templateLinkReducer(init, { type: "failed" }), { type: "retry" });
    expect(retried).toEqual({ status: "loading", cell: null, attempt: 1 });
  });
});
