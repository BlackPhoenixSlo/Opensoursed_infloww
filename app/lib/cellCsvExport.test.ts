import { beforeEach, describe, expect, it, vi } from "vitest";

const { perCreatorCell, relayFile, saveBlob } = vi.hoisted(() => ({
  perCreatorCell: vi.fn(),
  relayFile: vi.fn(),
  saveBlob: vi.fn(),
}));

vi.mock("@/lib/cellMap", () => ({
  perCreatorCell: (fn: (cellId: string | null) => Promise<unknown>) => perCreatorCell(fn),
}));

vi.mock("@/lib/relay", () => ({
  relayFile: (...a: unknown[]) => relayFile(...a),
}));

vi.mock("@/lib/saveFile", () => ({
  saveBlob: (...a: unknown[]) => saveBlob(...a),
}));

import { exportCsvAcrossCells, hasCsvAccountParam, mergeCsvTexts } from "./cellCsvExport";

beforeEach(() => {
  perCreatorCell.mockReset();
  relayFile.mockReset();
  saveBlob.mockReset().mockResolvedValue(undefined);
});

describe("mergeCsvTexts", () => {
  it.each<[string, string[], string]>([
    ["empty list", [], ""],
    ["all blank chunks", ["", "   "], ""],
    ["single Cell with BOM", ["\uFEFFa,b\n1,2\n"], "\uFEFFa,b\n1,2\n"],
    [
      "two Cells: drops second header and keeps BOM once",
      ["\uFEFFid,body\r\n1,hi\r\n", "\uFEFFid,body\r\n2,yo\r\n"],
      "\uFEFFid,body\r\n1,hi\r\n2,yo\r\n",
    ],
    [
      "preserves quoted multiline fields inside body",
      ["id,body\n1,\"line1\nline2\"\n", "id,body\n2,\"a\nb\"\n"],
      "id,body\n1,\"line1\nline2\"\n2,\"a\nb\"\n",
    ],
    [
      "skips header-only empty Cell and inserts newline when previous chunk lacked trailing newline",
      ["id,body\n1,a", "id,body\n", "id,body\n2,b\n"],
      "id,body\n1,a\n2,b\n",
    ],
  ])("%s", (_name, inputs, want) => {
    expect(mergeCsvTexts(inputs)).toBe(want);
  });
});

describe("hasCsvAccountParam", () => {
  it.each<[string, boolean]>([
    ["format=csv&from=2026-12-01", false],
    ["account_id=1001&format=csv", true],
    ["account=1001&format=csv", true],
    ["?account_id=1001", true],
    ["account_id=&format=csv", false],
  ])("%s -> %s", (q, want) => {
    expect(hasCsvAccountParam(q)).toBe(want);
  });
});

describe("exportCsvAcrossCells", () => {
  it("merges CSV files from all Creator Cells and saves once", async () => {
    relayFile
      .mockResolvedValueOnce({ blob: new Blob(["\uFEFFa,b\n1,x\n"]), name: "tips.csv" })
      .mockResolvedValueOnce({ blob: new Blob(["\uFEFFa,b\n2,y\n"]), name: null });
    perCreatorCell.mockImplementation(async (fn: (cellId: string | null) => Promise<unknown>) => [
      { cell: "s02", control: false, ok: true, value: await fn("s02") },
      { cell: "s03", control: false, ok: true, value: await fn("s03") },
    ]);

    const res = await exportCsvAcrossCells("/admin/tips-list", "from=2026-12-01&format=csv");
    expect(res).toEqual({ missing: [] });
    expect(relayFile.mock.calls).toEqual([
      ["/admin/tips-list?from=2026-12-01&format=csv", { cellId: "s02" }],
      ["/admin/tips-list?from=2026-12-01&format=csv", { cellId: "s03" }],
    ]);
    expect(saveBlob).toHaveBeenCalledTimes(1);
    const [filename, blob] = saveBlob.mock.calls[0];
    expect(filename).toBe("tips.csv");
    const saved = new TextDecoder("utf-8", { ignoreBOM: true }).decode(await (blob as Blob).arrayBuffer());
    expect(saved).toBe("\uFEFFa,b\n1,x\n2,y\n");
  });

  it("reports unreachable Cells while still saving answered Cells", async () => {
    relayFile.mockResolvedValueOnce({ blob: new Blob(["a,b\n1,x\n"]), name: null });
    perCreatorCell.mockImplementation(async (fn: (cellId: string | null) => Promise<unknown>) => [
      { cell: "s02", control: false, ok: true, value: await fn("s02") },
      { cell: "s03", control: false, ok: false, error: new Error("502") },
    ]);

    const res = await exportCsvAcrossCells("/admin/top-tippers", "format=csv");
    expect(res).toEqual({ missing: ["s03"] });
    expect(saveBlob.mock.calls[0][0]).toBe("top-tippers.csv");
  });
});
