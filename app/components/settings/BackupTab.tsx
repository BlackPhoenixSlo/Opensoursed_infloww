"use client";

import { useState } from "react";
import { Download } from "lucide-react";

import { Card, Section, SettingsPanel } from "@/components/settings/SettingsPanel";
import { ifAlert } from "@/components/ui/ifConfirm";
import { IfButton } from "@/components/ui/infloww";
import { useLeftCreatorSalesEnabled } from "@/lib/appliedSettings";
import { mergeCsvTexts } from "@/lib/cellCsvExport";
import { cellMode } from "@/lib/cellFlag";
import { perCreatorCell } from "@/lib/cellMap";
import { currentIdentityGen, relayFile } from "@/lib/relay";
import { saveBlob } from "@/lib/saveFile";
import { buildZipBlob, type ZipEntry } from "@/lib/zipStore";

const BACKUP_KINDS = ["creator_months", "chatter_months", "sales"] as const;
type BackupKind = (typeof BACKUP_KINDS)[number];
const CONTROL_LABEL = "Left Creators archive (Control)";

async function decodeBlob(blob: Blob): Promise<string> {
  const dec = new TextDecoder("utf-8", { ignoreBOM: true });
  return dec.decode(await blob.arrayBuffer());
}

async function readRelayCsv(
  load: () => Promise<{ blob: Blob; backupOwner?: string | null }>,
): Promise<{ ok: true; text: string; owner: string | null } | { ok: false; error: unknown }> {
  try {
    const file = await load();
    return { ok: true, text: await decodeBlob(file.blob), owner: file.backupOwner ?? null };
  } catch (error) {
    return { ok: false, error };
  }
}

export async function exportSalesBackupZip(): Promise<{ missing: string[] }> {
  const idGen = currentIdentityGen();
  let seenOwner: string | null = null;
  const assertSameIdentity = (owner?: string | null) => {
    if (currentIdentityGen() !== idGen) {
      throw new Error("Account changed during export. Please try again.");
    }
    if (owner) {
      if (seenOwner === null) seenOwner = owner;
      else if (seenOwner !== owner) {
        throw new Error("Account changed during export. Please try again.");
      }
    }
  };
  const asOf = new Date().toISOString();
  const qs = `?as_of=${encodeURIComponent(asOf)}`;
  const inCells = cellMode();
  const controlTexts: Partial<Record<BackupKind, string>> = {};
  let controlFailed = false;
  let firstError: unknown = null;
  let entries: ZipEntry[];
  let missing: string[];

  if (!inCells) {
    const liveTexts: Partial<Record<BackupKind, string>> = {};
    for (const kind of BACKUP_KINDS) {
      const [liveRes, leftRes] = await Promise.all([
        readRelayCsv(() => relayFile(`/admin/backup/sales/${kind}.csv${qs}`)),
        readRelayCsv(() => relayFile(`/admin/left-creators/backup/${kind}.csv${qs}`)),
      ]);
      assertSameIdentity();
      if (!liveRes.ok) throw liveRes.error;
      assertSameIdentity(liveRes.owner);
      liveTexts[kind] = liveRes.text;
      if (leftRes.ok) {
        assertSameIdentity(leftRes.owner);
        controlTexts[kind] = leftRes.text;
      } else {
        controlFailed = true;
      }
    }
    const enc = new TextEncoder();
    entries = BACKUP_KINDS.map((kind) => {
      const merged = mergeCsvTexts(controlFailed ? [liveTexts[kind]!] : [liveTexts[kind]!, controlTexts[kind]!]);
      delete liveTexts[kind];
      delete controlTexts[kind];
      return { name: `${kind}.csv`, data: enc.encode(merged) };
    });
    missing = controlFailed ? [CONTROL_LABEL] : [];
  } else {
    const cellTexts = new Map<string, Partial<Record<BackupKind, string>>>();
    const failedCells = new Set<string>();

    for (const kind of BACKUP_KINDS) {
      const [liveParts, leftRes] = await Promise.all([
        perCreatorCell((cellId) => relayFile(`/admin/backup/sales/${kind}.csv${qs}`, { cellId }), { timeoutMs: null }),
        readRelayCsv(() => relayFile(`/admin/left-creators/backup/${kind}.csv${qs}`)),
      ]);
      assertSameIdentity();

      if (leftRes.ok) {
        assertSameIdentity(leftRes.owner);
        controlTexts[kind] = leftRes.text;
      } else {
        controlFailed = true;
        if (firstError === null) firstError = leftRes.error;
      }

      const owners: (string | null)[] = [];
      await Promise.all(
        liveParts.map(async (part) => {
          const cell = part.cell ?? "unknown";
          if (!part.ok) {
            failedCells.add(cell);
            if (firstError === null) firstError = part.error;
            return;
          }
          try {
            owners.push(part.value.backupOwner ?? null);
            const text = await decodeBlob(part.value.blob);
            let byKind = cellTexts.get(cell);
            if (!byKind) {
              byKind = {};
              cellTexts.set(cell, byKind);
            }
            byKind[kind] = text;
          } catch (error) {
            failedCells.add(cell);
            if (firstError === null) firstError = error;
          }
        }),
      );
      for (const owner of owners) assertSameIdentity(owner);
      assertSameIdentity();
    }

    const healthyCells: string[] = [];
    for (const [cell, byKind] of cellTexts) {
      if (!failedCells.has(cell) && BACKUP_KINDS.every((k) => byKind[k] !== undefined)) {
        healthyCells.push(cell);
      } else {
        failedCells.add(cell);
      }
    }

    missing = [...failedCells].sort((a, b) => a.localeCompare(b));
    if (controlFailed) missing.push(CONTROL_LABEL);
    if (healthyCells.length === 0 && controlFailed) {
      const detail = firstError instanceof Error ? firstError.message : String(firstError ?? "All backup sources failed");
      throw new Error(`${missing.join(", ")} (${detail})`);
    }

    const enc = new TextEncoder();
    entries = BACKUP_KINDS.map((kind) => {
      const texts: string[] = healthyCells.map((cell) => {
        const byKind = cellTexts.get(cell)!;
        const text = byKind[kind]!;
        delete byKind[kind];
        return text;
      });
      if (!controlFailed) {
        texts.push(controlTexts[kind]!);
        delete controlTexts[kind];
      }
      return { name: `${kind}.csv`, data: enc.encode(mergeCsvTexts(texts)) };
    });
  }

  assertSameIdentity();
  const zipBlob = await buildZipBlob(entries);
  assertSameIdentity();
  const stamp = asOf.slice(0, 10);
  await saveBlob(`sales-backup-${stamp}.zip`, zipBlob);
  return { missing };
}

export default function BackupTab() {
  const salesArchiveEnabled = useLeftCreatorSalesEnabled();
  const [busy, setBusy] = useState(false);

  if (!salesArchiveEnabled) return null;

  const onDownload = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const { missing } = await exportSalesBackupZip();
      if (missing.length > 0 && typeof window !== "undefined") {
        await ifAlert(`Exported available Creators (skipped unreachable: ${missing.join(", ")}).`);
      }
    } catch (e) {
      if (typeof window !== "undefined") {
        await ifAlert(`Couldn't download sales backup: ${(e as Error)?.message || "unknown error"}`);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <SettingsPanel title="Backup">
      <Section>
        <Card title="Sales backup">
          <p className="mb-4 text-[length:var(--if-fs)] text-[var(--if-fg-2)]">
            Download one ZIP containing CSV files for all live and left Creators: monthly and month-to-date creator
            totals (<code>creator_months.csv</code>), monthly and month-to-date per-chatter totals (
            <code>chatter_months.csv</code>), and all PPV and tip rows (<code>sales.csv</code>, no messages).
          </p>
          <IfButton icon={Download} onClick={onDownload} disabled={busy}>
            {busy ? "Preparing backup…" : "Download sales backup"}
          </IfButton>
        </Card>
      </Section>
    </SettingsPanel>
  );
}
