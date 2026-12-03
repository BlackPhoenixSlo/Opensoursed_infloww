import { downloadBlob } from "@/lib/saveFile";

// OWASP CSV-injection start chars; relay csv_export.safe_cell is the same rule
const FORMULA_START = /^[=+\-@\t\r]/;
const INERT = /^([+-]?\d+(\.\d+)?|-)$/;

export function csvField(v: string | number): string {
  let s = String(v);
  if (typeof v === "string" && FORMULA_START.test(s) && !INERT.test(s)) s = `'${s}`;
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

export function csvBlob(rows: Array<Array<string | number>>): Blob {
  const lines = rows.map((cells) => cells.map(csvField).join(","));
  return new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
}

export function downloadCsv(fileName: string, rows: Array<Array<string | number>>): void {
  downloadBlob(fileName, csvBlob(rows));
}
