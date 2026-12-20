import { csvBlob } from "@/lib/csv";
import { saveBlob } from "@/lib/saveFile";
import { controlCell } from "@/lib/cellMap";
import { partialCellsLabel } from "@/lib/cellStats";
import { relayFile } from "@/lib/relay";

export type Cell = string | number | null;
export interface Section { title: string; rows: Cell[][]; failedCells?: string[] }
export type ExportFormat = "csv" | "xlsx";

export const usd = (cents: number): number => Math.round(cents) / 100;

const failedOf = (sections: Section[]) => [...new Set(sections.flatMap((s) => s.failedCells ?? []))];

export function sectionsToRows(sections: Section[]): Cell[][] {
  const failed = failedOf(sections);
  const head = failed.length ? [[partialCellsLabel(failed)]] : [];
  if (sections.length === 1) return [...head, ...sections[0].rows];
  return [...head, ...sections.flatMap((s, i) => [...(i ? [[]] : []), [s.title],
    ...(s.failedCells?.length ? [[partialCellsLabel(s.failedCells)]] : []), ...s.rows])];
}

export async function exportSections(name: string, sheet: string, sections: Section[], format: ExportFormat) {
  const rows = sectionsToRows(sections);
  const failed = failedOf(sections);
  const fileName = failed.length ? `${name}_partial-data_${failed.join("-")}-unavailable` : name;
  if (format === "csv") {
    await saveBlob(`${fileName}.csv`, csvBlob(rows.map((r) => r.map((c) => c ?? ""))));
    return;
  }
  const cellId = await controlCell();
  const { blob } = await relayFile("/admin/stats/xlsx", { cellId }, { sheet, rows });
  await saveBlob(`${fileName}.xlsx`, blob);
}

export async function mapLimit<T, R>(items: readonly T[], limit: number, fn: (item: T) => Promise<R>): Promise<R[]> {
  const out: R[] = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const i = next++;
      out[i] = await fn(items[i]);
    }
  };
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
  return out;
}
