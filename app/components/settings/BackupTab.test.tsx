import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { cellsState, salesArchiveState, identityState, perCreatorCell, refreshCellMap, relayFile, saveBlob, ifAlert } = vi.hoisted(() => ({
  cellsState: { on: false },
  salesArchiveState: { on: true },
  identityState: { gen: 1 },
  perCreatorCell: vi.fn(),
  refreshCellMap: vi.fn(),
  relayFile: vi.fn(),
  saveBlob: vi.fn(),
  ifAlert: vi.fn(),
}));

vi.mock("@/lib/appliedSettings", () => ({
  useLeftCreatorSalesEnabled: () => salesArchiveState.on,
}));

vi.mock("@/lib/cellFlag", () => ({
  cellMode: () => cellsState.on,
}));

vi.mock("@/lib/cellMap", () => ({
  perCreatorCell: (fn: (cellId: string | null) => Promise<unknown>) => perCreatorCell(fn),
  refreshCellMap: () => refreshCellMap(),
}));

vi.mock("@/lib/relay", () => ({
  currentIdentityGen: () => identityState.gen,
  relayFile: (...a: unknown[]) => relayFile(...a),
}));

vi.mock("@/lib/saveFile", () => ({
  saveBlob: (...a: unknown[]) => saveBlob(...a),
}));

vi.mock("@/components/ui/ifConfirm", () => ({
  ifAlert: (...a: unknown[]) => ifAlert(...a),
}));

import BackupTab from "@/components/settings/BackupTab";

function readZipEntries(bytes: Uint8Array): Record<string, string> {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const dec = new TextDecoder("utf-8", { ignoreBOM: true });
  let eocd = bytes.byteLength - 22;
  while (eocd >= 0 && view.getUint32(eocd, true) !== 0x06054b50) eocd--;
  const count = view.getUint16(eocd + 10, true);
  let pos = view.getUint32(eocd + 16, true);
  const out: Record<string, string> = {};
  for (let i = 0; i < count; i++) {
    const compSize = view.getUint32(pos + 20, true);
    const nameLen = view.getUint16(pos + 28, true);
    const extraLen = view.getUint16(pos + 30, true);
    const commentLen = view.getUint16(pos + 32, true);
    const localOffset = view.getUint32(pos + 42, true);
    const name = dec.decode(bytes.subarray(pos + 46, pos + 46 + nameLen));
    const localNameLen = view.getUint16(localOffset + 26, true);
    const localExtraLen = view.getUint16(localOffset + 28, true);
    const dataStart = localOffset + 30 + localNameLen + localExtraLen;
    out[name] = dec.decode(bytes.subarray(dataStart, dataStart + compSize));
    pos += 46 + nameLen + extraLen + commentLen;
  }
  return out;
}

beforeEach(() => {
  cellsState.on = false;
  salesArchiveState.on = true;
  identityState.gen = 1;
  perCreatorCell.mockReset();
  refreshCellMap.mockReset();
  relayFile.mockReset();
  saveBlob.mockReset().mockResolvedValue(undefined);
  ifAlert.mockReset().mockResolvedValue(undefined);
});

afterEach(() => cleanup());

describe("BackupTab", () => {
  it("in cell mode, fans out across Creator Cells + Control, merges CSVs into one ZIP, and alerts missing Cells", async () => {
    cellsState.on = true;
    const responses: Record<string, string> = {
      "s02:/admin/backup/sales/creator_months.csv": "\uFEFFcreator,month,total\nLiveA,2026-12,100\n",
      "ctrl:/admin/left-creators/backup/creator_months.csv": "\uFEFFcreator,month,total\nLeftA,2026-11,40\n",
      "s02:/admin/backup/sales/chatter_months.csv": "chatter,month,total\nC1,2026-12,80\n",
      "ctrl:/admin/left-creators/backup/chatter_months.csv": "chatter,month,total\nC2,2026-11,20\n",
      "s02:/admin/backup/sales/sales.csv": "id,kind,amount\n1,ppv,50\n",
      "ctrl:/admin/left-creators/backup/sales.csv": "id,kind,amount\n2,tip,15\n",
    };

    const seenAsOf = new Set<string>();
    relayFile.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
      const [basePath, query = ""] = path.split("?");
      const asOf = new URLSearchParams(query).get("as_of");
      expect(asOf).toBeTruthy();
      seenAsOf.add(asOf!);
      const key = `${ctx?.cellId ?? "ctrl"}:${basePath}`;
      const text = responses[key];
      if (!text) throw new Error(`unexpected ${key}`);
      return { blob: new Blob([text], { type: "text/csv" }), name: null };
    });

    perCreatorCell.mockImplementation(async (fn: (cellId: string | null) => Promise<unknown>) => [
      { cell: "s02", control: false, ok: true, value: await fn("s02") },
      { cell: "s03", control: false, ok: false, error: new Error("502") },
    ]);

    render(<BackupTab />);
    fireEvent.click(screen.getByRole("button", { name: /download sales backup/i }));

    await waitFor(() => expect(saveBlob).toHaveBeenCalledTimes(1));
    expect(seenAsOf.size).toBe(1);
    expect(perCreatorCell).toHaveBeenCalledTimes(3);

    const [filename, blob] = saveBlob.mock.calls[0] as [string, Blob];
    expect(filename).toMatch(/^sales-backup-\d{4}-\d{2}-\d{2}\.zip$/);
    const entries = readZipEntries(new Uint8Array(await blob.arrayBuffer()));
    expect(entries).toEqual({
      "creator_months.csv": "\uFEFFcreator,month,total\nLiveA,2026-12,100\nLeftA,2026-11,40\n",
      "chatter_months.csv": "chatter,month,total\nC1,2026-12,80\nC2,2026-11,20\n",
      "sales.csv": "id,kind,amount\n1,ppv,50\n2,tip,15\n",
    });

    await waitFor(() => expect(ifAlert).toHaveBeenCalledTimes(1));
    expect(ifAlert.mock.calls[0][0]).toContain("s03");
  });

  it("in single-host mode, fetches live and left CSVs directly without perCreatorCell or refreshCellMap", async () => {
    cellsState.on = false;
    const responses: Record<string, string> = {
      "/admin/backup/sales/creator_months.csv": "creator,month,total\nLive1,2026-12,300\n",
      "/admin/left-creators/backup/creator_months.csv": "creator,month,total\nLeft1,2026-10,90\n",
      "/admin/backup/sales/chatter_months.csv": "chatter,month,total\nChat1,2026-12,200\n",
      "/admin/left-creators/backup/chatter_months.csv": "chatter,month,total\n",
      "/admin/backup/sales/sales.csv": "id,kind,amount\n10,tip,30\n",
      "/admin/left-creators/backup/sales.csv": "id,kind,amount\n11,ppv,60\n",
    };

    relayFile.mockImplementation(async (path: string) => {
      const [basePath] = path.split("?");
      const text = responses[basePath];
      if (!text) throw new Error(`unexpected ${basePath}`);
      return { blob: new Blob([text], { type: "text/csv" }), name: null };
    });

    render(<BackupTab />);
    fireEvent.click(screen.getByRole("button", { name: /download sales backup/i }));

    await waitFor(() => expect(saveBlob).toHaveBeenCalledTimes(1));
    expect(perCreatorCell).not.toHaveBeenCalled();
    expect(refreshCellMap).not.toHaveBeenCalled();
    expect(ifAlert).not.toHaveBeenCalled();

    const [filename, blob] = saveBlob.mock.calls[0] as [string, Blob];
    expect(filename).toMatch(/^sales-backup-\d{4}-\d{2}-\d{2}\.zip$/);
    const entries = readZipEntries(new Uint8Array(await blob.arrayBuffer()));
    expect(entries).toEqual({
      "creator_months.csv": "creator,month,total\nLive1,2026-12,300\nLeft1,2026-10,90\n",
      "chatter_months.csv": "chatter,month,total\nChat1,2026-12,200\n",
      "sales.csv": "id,kind,amount\n10,tip,30\n11,ppv,60\n",
    });
  });

  it("alerts on fetch failure and re-enables the button", async () => {
    cellsState.on = false;
    relayFile.mockRejectedValue(new Error("network down"));

    render(<BackupTab />);
    const btn = screen.getByRole("button", { name: /download sales backup/i });
    fireEvent.click(btn);

    await waitFor(() => expect(ifAlert).toHaveBeenCalledTimes(1));
    expect(ifAlert.mock.calls[0][0]).toContain("network down");
    expect(saveBlob).not.toHaveBeenCalled();
    expect(btn).not.toBeDisabled();
  });

  it("excludes a Cell from all 3 CSVs when it fails on one kind and alerts that Cell", async () => {
    cellsState.on = true;
    const responses: Record<string, string> = {
      "s02:/admin/backup/sales/creator_months.csv": "creator,month,total\nLiveA,2026-12,100\n",
      "s03:/admin/backup/sales/creator_months.csv": "creator,month,total\nLiveB,2026-12,250\n",
      "ctrl:/admin/left-creators/backup/creator_months.csv": "creator,month,total\nLeftA,2026-11,40\n",
      "s02:/admin/backup/sales/chatter_months.csv": "chatter,month,total\nC1,2026-12,80\n",
      "s03:/admin/backup/sales/chatter_months.csv": "chatter,month,total\nC_B,2026-12,120\n",
      "ctrl:/admin/left-creators/backup/chatter_months.csv": "chatter,month,total\nC2,2026-11,20\n",
      "s02:/admin/backup/sales/sales.csv": "id,kind,amount\n1,ppv,50\n",
      "ctrl:/admin/left-creators/backup/sales.csv": "id,kind,amount\n2,tip,15\n",
    };

    relayFile.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
      const [basePath] = path.split("?");
      const key = `${ctx?.cellId ?? "ctrl"}:${basePath}`;
      const text = responses[key];
      if (!text) throw new Error(`failed ${key}`);
      return { blob: new Blob([text], { type: "text/csv" }), name: null };
    });

    perCreatorCell.mockImplementation(async (fn: (cellId: string | null) => Promise<unknown>) => {
      const results = [];
      for (const cell of ["s02", "s03"]) {
        try {
          results.push({ cell, control: false, ok: true, value: await fn(cell) });
        } catch (error) {
          results.push({ cell, control: false, ok: false, error });
        }
      }
      return results;
    });

    render(<BackupTab />);
    fireEvent.click(screen.getByRole("button", { name: /download sales backup/i }));

    await waitFor(() => expect(saveBlob).toHaveBeenCalledTimes(1));
    const [, blob] = saveBlob.mock.calls[0] as [string, Blob];
    const entries = readZipEntries(new Uint8Array(await blob.arrayBuffer()));
    expect(entries).toEqual({
      "creator_months.csv": "creator,month,total\nLiveA,2026-12,100\nLeftA,2026-11,40\n",
      "chatter_months.csv": "chatter,month,total\nC1,2026-12,80\nC2,2026-11,20\n",
      "sales.csv": "id,kind,amount\n1,ppv,50\n2,tip,15\n",
    });

    await waitFor(() => expect(ifAlert).toHaveBeenCalledTimes(1));
    expect(ifAlert.mock.calls[0][0]).toContain("s03");
  });

  it("keeps live Cell exports, drops partial Control rows, and warns when Control fails", async () => {
    cellsState.on = true;
    const responses: Record<string, string> = {
      "s02:/admin/backup/sales/creator_months.csv": "creator,month,total\nLiveA,2026-12,100\n",
      "ctrl:/admin/left-creators/backup/creator_months.csv": "creator,month,total\nLeftA,2026-11,40\n",
      "s02:/admin/backup/sales/chatter_months.csv": "chatter,month,total\nC1,2026-12,80\n",
      "s02:/admin/backup/sales/sales.csv": "id,kind,amount\n1,ppv,50\n",
      "ctrl:/admin/left-creators/backup/sales.csv": "id,kind,amount\n2,tip,15\n",
    };

    relayFile.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
      const [basePath] = path.split("?");
      const key = `${ctx?.cellId ?? "ctrl"}:${basePath}`;
      const text = responses[key];
      if (!text) throw new Error(`control down ${key}`);
      return { blob: new Blob([text], { type: "text/csv" }), name: null };
    });

    perCreatorCell.mockImplementation(async (fn: (cellId: string | null) => Promise<unknown>) => [
      { cell: "s02", control: false, ok: true, value: await fn("s02") },
    ]);

    render(<BackupTab />);
    fireEvent.click(screen.getByRole("button", { name: /download sales backup/i }));

    await waitFor(() => expect(saveBlob).toHaveBeenCalledTimes(1));
    const [, blob] = saveBlob.mock.calls[0] as [string, Blob];
    const entries = readZipEntries(new Uint8Array(await blob.arrayBuffer()));
    expect(entries).toEqual({
      "creator_months.csv": "creator,month,total\nLiveA,2026-12,100\n",
      "chatter_months.csv": "chatter,month,total\nC1,2026-12,80\n",
      "sales.csv": "id,kind,amount\n1,ppv,50\n",
    });

    await waitFor(() => expect(ifAlert).toHaveBeenCalledTimes(1));
    expect(ifAlert.mock.calls[0][0]).toContain("Left Creators archive (Control)");
  });

  it("alerts clearly and skips download when both live Cells and Control fail", async () => {
    cellsState.on = true;
    relayFile.mockRejectedValue(new Error("control 503"));
    perCreatorCell.mockResolvedValue([
      { cell: "s02", control: false, ok: false, error: new Error("cell 502") },
    ]);

    render(<BackupTab />);
    fireEvent.click(screen.getByRole("button", { name: /download sales backup/i }));

    await waitFor(() => expect(ifAlert).toHaveBeenCalledTimes(1));
    expect(ifAlert.mock.calls[0][0]).toContain("Couldn't download sales backup:");
    expect(ifAlert.mock.calls[0][0]).toContain("s02");
    expect(ifAlert.mock.calls[0][0]).toContain("Left Creators archive (Control)");
    expect(saveBlob).not.toHaveBeenCalled();
  });

  it("renders nothing when left-creator sales is disabled", () => {
    salesArchiveState.on = false;
    const { container } = render(<BackupTab />);
    expect(container.firstChild).toBeNull();
  });

  it("aborts and discards data if principal identity changes mid-export", async () => {
    cellsState.on = false;
    let calls = 0;
    relayFile.mockImplementation(async () => {
      calls += 1;
      if (calls === 2) identityState.gen += 1;
      return { blob: new Blob(["col\n1\n"], { type: "text/csv" }), name: null };
    });

    render(<BackupTab />);
    fireEvent.click(screen.getByRole("button", { name: /download sales backup/i }));

    await waitFor(() => expect(ifAlert).toHaveBeenCalledTimes(1));
    expect(ifAlert.mock.calls[0][0]).toContain("Account changed during export");
    expect(saveBlob).not.toHaveBeenCalled();
  });

  it("aborts when server X-Backup-Owner header changes mid-export (hidden-tab cookie switch)", async () => {
    cellsState.on = false;
    let calls = 0;
    relayFile.mockImplementation(async () => {
      calls += 1;
      return {
        blob: new Blob(["col\n1\n"], { type: "text/csv" }),
        name: null,
        backupOwner: calls === 1 ? "owner_a_hash" : "owner_b_hash",
      };
    });

    render(<BackupTab />);
    fireEvent.click(screen.getByRole("button", { name: /download sales backup/i }));

    await waitFor(() => expect(ifAlert).toHaveBeenCalledTimes(1));
    expect(ifAlert.mock.calls[0][0]).toContain("Account changed during export");
    expect(saveBlob).not.toHaveBeenCalled();
  });

  it("aligns columns by name when Cells return mismatched CSV headers during a rolling deploy", async () => {
    cellsState.on = true;
    const responses: Record<string, string> = {
      "s02:/admin/backup/sales/creator_months.csv": "account_id,month,currency,gross_cents\nLiveA,2026-12,EUR,1000\n",
      "s03:/admin/backup/sales/creator_months.csv": "account_id,month,gross_cents\nLiveB,2026-12,2500\n",
      "ctrl:/admin/left-creators/backup/creator_months.csv": "account_id,month,currency,gross_cents\n",
      "s02:/admin/backup/sales/chatter_months.csv": "account_id,gross_cents\nLiveA,1000\n",
      "s03:/admin/backup/sales/chatter_months.csv": "account_id,gross_cents\nLiveB,2500\n",
      "ctrl:/admin/left-creators/backup/chatter_months.csv": "account_id,gross_cents\n",
      "s02:/admin/backup/sales/sales.csv": "id,amount\n1,1000\n",
      "s03:/admin/backup/sales/sales.csv": "id,amount\n2,2500\n",
      "ctrl:/admin/left-creators/backup/sales.csv": "id,amount\n",
    };

    relayFile.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
      const [basePath] = path.split("?");
      const key = `${ctx?.cellId ?? "ctrl"}:${basePath}`;
      return { blob: new Blob([responses[key]], { type: "text/csv" }), name: null, backupOwner: "same_owner" };
    });

    perCreatorCell.mockImplementation(async (fn: (cellId: string | null) => Promise<unknown>) => [
      { cell: "s02", control: false, ok: true, value: await fn("s02") },
      { cell: "s03", control: false, ok: true, value: await fn("s03") },
    ]);

    render(<BackupTab />);
    fireEvent.click(screen.getByRole("button", { name: /download sales backup/i }));

    await waitFor(() => expect(saveBlob).toHaveBeenCalledTimes(1));
    const [, blob] = saveBlob.mock.calls[0] as [string, Blob];
    const entries = readZipEntries(new Uint8Array(await blob.arrayBuffer()));
    expect(entries["creator_months.csv"]).toBe(
      "account_id,month,currency,gross_cents\nLiveA,2026-12,EUR,1000\nLiveB,2026-12,,2500\n",
    );
  });
});
