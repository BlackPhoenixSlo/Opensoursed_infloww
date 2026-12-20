import { describe, expect, it, vi } from "vitest";

import { saveBlob } from "@/lib/saveFile";
import { exportSections, mapLimit, sectionsToRows, usd } from "@/lib/reportExport";

vi.mock("@/lib/saveFile", () => ({ saveBlob: vi.fn() }));
vi.mock("@/lib/cellMap", () => ({ controlCell: vi.fn(async () => "c1") }));
vi.mock("@/lib/relay", () => ({ relayFile: vi.fn(async () => ({ blob: new Blob(["x"]) })) }));

describe("sectionsToRows", () => {
  it("writes a lone section as its rows, several under their titles with a blank line between", () => {
    const total = { title: "Total", rows: [["Creator", "Total earnings"], ["Ann", 12.5]] };
    const day = { title: "By day", rows: [["Day", "Creator"], ["2026-10-01", "Ann"]] };
    expect(sectionsToRows([total])).toEqual(total.rows);
    expect(sectionsToRows([total, day])).toEqual([
      ["Total"], ["Creator", "Total earnings"], ["Ann", 12.5], [], ["By day"], ["Day", "Creator"], ["2026-10-01", "Ann"],
    ]);
  });

  it("partial sections: the first row names every missing Cell, each section its own", () => {
    const total = { title: "Total", rows: [["Ann", 12.5]], failedCells: ["s03"] };
    const day = { title: "By day", rows: [["2026-10-01", "Ann"]], failedCells: ["s04"] };
    expect(sectionsToRows([total])).toEqual([["Partial data · s03 unavailable"], ["Ann", 12.5]]);
    expect(sectionsToRows([total, day])).toEqual([["Partial data · s03, s04 unavailable"],
      ["Total"], ["Partial data · s03 unavailable"], ["Ann", 12.5], [],
      ["By day"], ["Partial data · s04 unavailable"], ["2026-10-01", "Ann"]]);
  });
});

describe("usd", () => {
  it("is dollars to the cent, a number", () => {
    expect(usd(1234)).toBe(12.34);
    expect(usd(-50)).toBe(-0.5);
    expect(usd(1234.6)).toBe(12.35);
  });
});

describe("mapLimit", () => {
  it("runs at most `limit` at a time and keeps the order", async () => {
    let running = 0;
    let peak = 0;
    const out = await mapLimit([5, 1, 4, 2, 3], 2, async (n) => {
      running++;
      peak = Math.max(peak, running);
      await new Promise((r) => setTimeout(r, n));
      running--;
      return n * 10;
    });
    expect(out).toEqual([50, 10, 40, 20, 30]);
    expect(peak).toBe(2);
    expect(await mapLimit([], 4, async (n: number) => n)).toEqual([]);
  });
});

describe("exportSections", () => {
  const sections = [{ title: "T", rows: [["a", null]] }];
  it.each(["csv", "xlsx"] as const)("%s: settles only after the save, rejects when the save fails", async (format) => {
    const save = vi.mocked(saveBlob).mockReset();
    let finish!: () => void;
    save.mockReturnValueOnce(new Promise((r) => { finish = r; }));
    let done = false;
    const run = exportSections("r", "S", sections, format).then(() => { done = true; });
    await vi.waitFor(() => expect(save).toHaveBeenCalled());
    expect(done).toBe(false);
    expect(save.mock.calls.at(-1)![0]).toBe(`r.${format}`);
    finish();
    await run;
    expect(done).toBe(true);
    save.mockRejectedValueOnce(new Error("Couldn't save the file"));
    await expect(exportSections("r", "S", sections, format)).rejects.toThrow("Couldn't save the file");
  });

  it.each(["csv", "xlsx"] as const)("%s: a partial file's name says so", async (format) => {
    const save = vi.mocked(saveBlob).mockReset();
    await exportSections("r", "S", [{ title: "T", rows: [["a"]], failedCells: ["s03", "s04"] }], format);
    expect(save.mock.calls.at(-1)![0]).toBe(`r_partial-data_s03-s04-unavailable.${format}`);
  });
});
