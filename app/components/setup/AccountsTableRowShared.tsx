"use client";

import { EllipsisVertical, Pencil, Plus, Trash2, type LucideIcon } from "lucide-react";
import { useState, type ReactNode } from "react";

import { HB_TABLE } from "@/components/ui/infloww";
import { useOutsideClose } from "@/components/ui/Menu";
import { ROW_LINK_TITLE as ROW_LINK } from "@/components/setup/addCreatorMeta";
import type { DraftCreator } from "@/lib/creatorProfiles";
import { cn } from "@/lib/utils";

const HB_DIM = "text-white/[.62] [html[data-theme=light]_&]:text-black/[.62]";

export const NOT_WIRED = "not wired";
const FILL = cn(
  "bg-[#2c2c2c] hover:bg-[#383838] disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:bg-[#2c2c2c]",
  "text-white [html[data-theme=light]_&]:bg-black/[.09] [html[data-theme=light]_&]:text-fg",
);
export const ACT = cn("inline-flex h-7 w-7 items-center justify-center rounded-md", FILL);
export const MENU_BOX = cn(
  "fixed z-50 w-max min-w-48 rounded-lg border border-white/[.09] bg-panel p-1 shadow-lg",
  "[html[data-theme=light]_&]:border-black/[.09]",
);
export const MENU_ROW = "block w-full rounded px-3 py-[5px] text-left text-sm leading-[22px]";
export const MENU_ON = "text-white hover:bg-white/[.055] [html[data-theme=light]_&]:text-fg [html[data-theme=light]_&]:hover:bg-black/[.055]";
export const MENU_OFF = "cursor-not-allowed text-white/[.38] [html[data-theme=light]_&]:text-black/[.38]";
export const MENU_RULE = "mt-1 border-t border-white/[.09] pt-1 [html[data-theme=light]_&]:border-black/[.09]";
export const STICKY = cn(
  "md:sticky md:right-0 bg-panel border-l border-[#2c2c2c] [html[data-theme=light]_&]:border-black/[.09]",
);

export function DraftRow({ columns, draft, onLink, onEdit, onDelete }: {
  columns: ReadonlyArray<{ key: string; sticky?: boolean }>;
  draft: DraftCreator;
  onLink?: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { open, setOpen, ref } = useOutsideClose();
  const [pos, setPos] = useState<{ top: number; right: number } | null>(null);
  const menuItem = (text: string, run: () => void, Icon: LucideIcon, danger?: boolean) => (
    <button
      type="button" role="menuitem" onClick={() => { setOpen(false); run(); }}
      className={cn(MENU_ROW, "flex items-center gap-2", MENU_ON, danger && "text-err")}
    >
      <Icon className="h-4 w-4 shrink-0" aria-hidden />{text}
    </button>
  );
  const cell = (key: string): ReactNode => {
    switch (key) {
      case "creators-manage#30":
        return (
          <div className="flex items-center gap-3">
            {draft.avatar
              ? <img src={draft.avatar} alt="" aria-hidden className="h-6 w-6 shrink-0 rounded-full object-cover" />
              : <span aria-hidden className="h-6 w-6 shrink-0 rounded-full bg-white/[.09]" />}
            <span className="truncate">{draft.name}</span>
          </div>
        );
      case "creators-manage#39":
        return <span className={HB_DIM}>Pending connection</span>;
      case "creators-manage#43":
        return (
          <div ref={ref} className="flex items-center gap-2">
            <button
              type="button" aria-label={ROW_LINK} title={onLink ? ROW_LINK : NOT_WIRED} disabled={!onLink}
              onClick={onLink} className={ACT}
            >
              <Plus className="h-4 w-4" aria-hidden />
            </button>
            <button
              type="button" aria-label={`More actions for ${draft.name}`} aria-haspopup="menu" aria-expanded={open}
              onClick={(e) => {
                const r = e.currentTarget.getBoundingClientRect();
                setPos({ top: r.bottom + 4, right: Math.max(8, window.innerWidth - r.right) });
                setOpen((o) => !o);
              }}
              className={ACT}
            >
              <EllipsisVertical className="h-4 w-4" aria-hidden />
            </button>
            {open && pos && (
              <div role="menu" aria-label={`Actions for ${draft.name}`} className={MENU_BOX} style={{ top: pos.top, right: pos.right }}>
                {menuItem("Edit", onEdit, Pencil)}
                {menuItem("Delete", onDelete, Trash2, true)}
              </div>
            )}
          </div>
        );
      default:
        return null;
    }
  };
  return (
    <tr className={HB_TABLE.row}>
      {columns.map((c) => (
        <td key={c.key} className={cn(HB_TABLE.td, c.sticky && STICKY)}>{cell(c.key)}</td>
      ))}
    </tr>
  );
}
