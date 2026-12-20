"use client";


import { Upload } from "lucide-react";
import { useRef, useState } from "react";
import { createPortal } from "react-dom";

import { useActionAllowed } from "@/components/shell/useGrantedPages";
import { MENU_PANEL, useOutsideClose } from "@/components/ui/Menu";
import { Button } from "@/components/ui/primitives";
import { useAnchoredPanel } from "@/hooks/useAnchoredPanel";
import { POPUP_Z, useHydrated, usePortalOwner } from "@/hooks/usePopupDismiss";
import { type ExportFormat, type Section, exportSections } from "@/lib/reportExport";
import { cn } from "@/lib/utils";

export type ExportDisplay = "total" | "day" | "creator";

export interface ExportChoice {
  displays: ExportDisplay[];
  allFields: boolean;
  net: boolean;
  format: ExportFormat;
}

const DISPLAY_LABEL: Record<ExportDisplay, string> = {
  total: "Display total", day: "Display by day", creator: "Display by creator",
};
const LEGEND = "text-[11px] uppercase tracking-wide text-fg-dim mb-1";
const OPTION = "flex items-center gap-2 py-0.5 text-xs text-fg";

export default function ExportMenu({ fileName, sheet, displays, fields = false, net, build, className, disabled = false }: {
  fileName: string;
  sheet: string;
  displays: readonly ExportDisplay[];
  fields?: boolean;
  net?: boolean;
  build: (choice: ExportChoice) => Section[] | Promise<Section[]>;
  className?: string;
  disabled?: boolean;
}) {
  const allowed = useActionAllowed("export");
  const panelRef = useRef<HTMLDivElement>(null);
  const { open, setOpen, ref } = useOutsideClose({ extraRefs: [panelRef] });
  const hydrated = useHydrated();
  const isOpen = open && !disabled;
  usePortalOwner(panelRef, ref, isOpen);
  const style = useAnchoredPanel(isOpen, setOpen, ref, panelRef, "right", { width: 240, height: 300 });
  const [picked, setPicked] = useState<Set<ExportDisplay>>(() => new Set(displays.slice(0, 1)));
  const [allFields, setAllFields] = useState(false);
  const [netPick, setNetPick] = useState<boolean | null>(null);
  const [format, setFormat] = useState<ExportFormat>("csv");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!allowed) return null;

  const chosen = displays.filter((d) => picked.has(d));
  const toggle = (d: ExportDisplay) => setPicked((prev) => {
    const next = new Set(prev);
    if (next.has(d)) next.delete(d); else next.add(d);
    return next;
  });
  const download = async () => {
    setBusy(true);
    setError(null);
    try {
      const sections = await build({ displays: chosen, allFields, net: netPick ?? net ?? false, format });
      await exportSections(fileName, sheet, sections, format);
      setOpen(false);
    } catch (e) {
      setError((e as Error)?.message || "Export failed");
    } finally {
      setBusy(false);
    }
  };

  const panel = isOpen ? (
    <div
      ref={panelRef}
      role="dialog"
      aria-label="Export"
      style={style}
      className={cn(MENU_PANEL, "fixed mt-0 w-60 max-w-[calc(100vw-16px)] overflow-y-auto p-3 space-y-3", POPUP_Z)}
    >
      {fields && (
        <fieldset>
          <legend className={LEGEND}>Fields</legend>
          <label className={OPTION}>
            <input type="radio" checked={allFields} onChange={() => setAllFields(true)} />All data fields
          </label>
          <label className={OPTION} title="As selected in Custom metrics">
            <input type="radio" checked={!allFields} onChange={() => setAllFields(false)} />Selected fields
          </label>
        </fieldset>
      )}
      {net !== undefined && (
        <fieldset>
          <legend className={LEGEND}>Earnings</legend>
          <label className={OPTION}>
            <input type="radio" checked={!(netPick ?? net)} onChange={() => setNetPick(false)} />Gross
          </label>
          <label className={OPTION}>
            <input type="radio" checked={netPick ?? net} onChange={() => setNetPick(true)} />Net
          </label>
        </fieldset>
      )}
      <fieldset>
        <legend className={LEGEND}>Display</legend>
        {displays.map((d) => (
          <label key={d} className={OPTION}>
            <input type="checkbox" checked={picked.has(d)} onChange={() => toggle(d)} />{DISPLAY_LABEL[d]}
          </label>
        ))}
      </fieldset>
      <fieldset>
        <legend className={LEGEND}>Format</legend>
        <label className={OPTION}>
          <input type="radio" checked={format === "csv"} onChange={() => setFormat("csv")} />CSV
        </label>
        <label className={OPTION}>
          <input type="radio" checked={format === "xlsx"} onChange={() => setFormat("xlsx")} />Excel (.xlsx)
        </label>
      </fieldset>
      {error && <p role="alert" className="text-xs text-err">{error}</p>}
      <Button type="button" size="sm" className="w-full" disabled={busy || chosen.length === 0} onClick={download}>
        {busy ? "Preparing…" : "Download"}
      </Button>
    </div>
  ) : null;

  return (
    <div ref={ref} className="relative inline-block text-left">
      <Button type="button" size="sm" variant="secondary" aria-haspopup="dialog" aria-expanded={isOpen}
        disabled={disabled}
        onClick={() => !disabled && setOpen((o) => !o)} className={className}>
        <Upload size={16} aria-hidden />
        Export
      </Button>
      {panel && (hydrated ? createPortal(panel, document.body) : panel)}
    </div>
  );
}
