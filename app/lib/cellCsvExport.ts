"use client";

import { perCreatorCell } from "@/lib/cellMap";
import { missingCells } from "@/lib/cellRelays";
import { relayFile } from "@/lib/relay";
import { answered } from "@/lib/relayParts";
import { saveBlob } from "@/lib/saveFile";

export function hasCsvAccountParam(query: string): boolean {
  const p = new URLSearchParams(query.startsWith("?") ? query.slice(1) : query);
  return !!(p.get("account_id") || p.get("account"));
}

function parseCsvRows(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(field);
      field = "";
    } else if (ch === "\r" || ch === "\n") {
      if (ch === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      field = "";
      rows.push(row);
      row = [];
    } else {
      field += ch;
    }
  }
  if (field.length > 0 || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  return rows;
}

function encodeCsvRow(cells: readonly string[]): string {
  return cells
    .map((cell) => (/[",\r\n]/.test(cell) ? `"${cell.replace(/"/g, '""')}"` : cell))
    .join(",");
}

export function mergeCsvTexts(texts: readonly string[]): string {
  const nonEmpty = texts.filter((t) => t.trim().length > 0);
  if (nonEmpty.length === 0) return "";
  const bom = nonEmpty[0].startsWith("\uFEFF") ? "\uFEFF" : "";
  const cleaned = nonEmpty.map((t) => (t.startsWith("\uFEFF") ? t.slice(1) : t));
  const firstHeader = cleaned[0].split(/\r?\n/, 1)[0];
  const sameHeader = cleaned.every((t) => t.split(/\r?\n/, 1)[0] === firstHeader);
  if (sameHeader) {
    let out = cleaned[0];
    for (let i = 1; i < cleaned.length; i++) {
      const nl = cleaned[i].indexOf("\n");
      const body = nl === -1 ? "" : cleaned[i].slice(nl + 1);
      if (!body) continue;
      if (!out.endsWith("\n")) out += "\n";
      out += body;
    }
    return bom + out;
  }
  const parsed = cleaned.map((t) => parseCsvRows(t)).filter((r) => r.length > 0);
  const unionHeader: string[] = [];
  for (const rows of parsed) {
    for (const col of rows[0]) {
      if (!unionHeader.includes(col)) unionHeader.push(col);
    }
  }
  const outLines = [encodeCsvRow(unionHeader)];
  for (const rows of parsed) {
    const colIndex = new Map(rows[0].map((col, idx) => [col, idx]));
    for (let r = 1; r < rows.length; r++) {
      const src = rows[r];
      if (src.length === 1 && src[0] === "") continue;
      outLines.push(encodeCsvRow(unionHeader.map((col) => {
        const idx = colIndex.get(col);
        return idx === undefined ? "" : (src[idx] ?? "");
      })));
    }
  }
  return `${bom}${outLines.join("\n")}\n`;
}

export async function exportCsvAcrossCells(path: string, query: string): Promise<{ missing: string[] }> {
  const clean = query.startsWith("?") ? query.slice(1) : query;
  const full = clean ? `${path}?${clean}` : path;
  const parts = await perCreatorCell((cellId) => relayFile(full, { cellId }), { timeoutMs: null });
  const ok = answered(parts);
  const dec = new TextDecoder("utf-8", { ignoreBOM: true });
  const texts = await Promise.all(ok.map(async (p) => dec.decode(await p.value.blob.arrayBuffer())));
  const merged = mergeCsvTexts(texts);
  const name = ok.find((p) => p.value.name)?.value.name ?? `${path.split("/").pop() || "export"}.csv`;
  await saveBlob(name, new Blob([merged], { type: "text/csv;charset=utf-8" }));
  return { missing: missingCells(parts) };
}
