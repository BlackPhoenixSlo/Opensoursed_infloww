"use client";

import { EllipsisVertical, Pencil, Plus, Trash2, type LucideIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { HB_TABLE } from "@/components/ui/infloww";
import { menuKeys, useOutsideClose } from "@/components/ui/Menu";
import { ROW_LINK_TITLE as ROW_LINK } from "@/components/setup/addCreatorMeta";
import { POPUP_Z, useHydrated, usePortalOwner } from "@/hooks/usePopupDismiss";
import { anchorPanel, type PopoverCoords } from "@/lib/anchorPanel";
import type { DraftCreator } from "@/lib/creatorProfiles";
import { cn } from "@/lib/utils";

const HB_DIM = "text-white/[.62] [html[data-theme=light]_&]:text-black/[.62]";

const FILL = cn(
  "bg-[#2c2c2c] hover:bg-[#383838] disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:bg-[#2c2c2c]",
  "text-white [html[data-theme=light]_&]:bg-black/[.09] [html[data-theme=light]_&]:text-fg",
);
export const ACT = cn("inline-flex h-7 w-7 items-center justify-center rounded-md", FILL);
export const MENU_BOX = cn(
  "fixed w-max min-w-48 rounded-lg border border-white/[.09] bg-panel p-1 shadow-lg",
  POPUP_Z,
  "[html[data-theme=light]_&]:border-black/[.09]",
);
const MENU_W = 192;
export const MENU_ROW = "block w-full rounded px-3 py-[5px] text-left text-sm leading-[22px]";
export const MENU_ON = "text-white hover:bg-white/[.055] [html[data-theme=light]_&]:text-fg [html[data-theme=light]_&]:hover:bg-black/[.055]";
export const MENU_OFF = "cursor-not-allowed text-white/[.38] [html[data-theme=light]_&]:text-black/[.38]";
export const MENU_RULE = "mt-1 border-t border-white/[.09] pt-1 [html[data-theme=light]_&]:border-black/[.09]";
export const ROW_HOVER = "group hover:bg-[#1f1f1f] [html[data-theme=light]_&]:hover:bg-[#f5f5f5]";
export const STICKY = cn(
  "sticky right-0 z-10 bg-panel border-l border-[#2c2c2c] [html[data-theme=light]_&]:border-black/[.09]",
);
export const STICKY_ROW = cn(
  STICKY,
  "group-hover:bg-[#1f1f1f] [html[data-theme=light]_&]:group-hover:bg-[#f5f5f5]",
);

export function RowActionMenu({ label, menuLabel, estHeight, children }: {
  label: string;
  menuLabel: string;
  estHeight: number;
  children: (close: () => void) => ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const { open, setOpen, ref: triggerRef } = useOutsideClose<HTMLButtonElement>(panelRef);
  const hydrated = useHydrated();
  usePortalOwner(panelRef, triggerRef, open);
  const [at, setAt] = useState<PopoverCoords | null>(null);
  const close = useCallback(() => setOpen(false), [setOpen]);
  const closeRefocus = useCallback(() => {
    setOpen(false);
    triggerRef.current?.focus();
  }, [setOpen, triggerRef]);

  useEffect(() => {
    if (!open) return;
    const onScroll = (ev: Event) => {
      if (!(ev.target instanceof Node) || !panelRef.current?.contains(ev.target)) setOpen(false);
    };
    window.addEventListener("scroll", onScroll, true);
    return () => window.removeEventListener("scroll", onScroll, true);
  }, [open, setOpen]);

  const toggle = (e: React.MouseEvent<HTMLButtonElement>) => {
    if (!open) {
      const viewport = { width: window.innerWidth, height: window.innerHeight };
      const panel = { width: MENU_W, height: estHeight };
      setAt(anchorPanel(e.currentTarget.getBoundingClientRect(), panel, viewport, "right", 4));
    }
    setOpen(!open);
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={toggle}
        onKeyDown={(e) => open && menuKeys(e, closeRefocus, panelRef.current)}
        className={ACT}
      >
        <EllipsisVertical className="h-4 w-4" aria-hidden />
      </button>
      {open && at && hydrated && createPortal(
        <div
          ref={panelRef}
          role="menu"
          aria-label={menuLabel}
          data-side={at.top === undefined ? "top" : "bottom"}
          className={cn(MENU_BOX, "overflow-y-auto")}
          style={at}
          onKeyDown={(e) => menuKeys(e, closeRefocus, panelRef.current)}
        >
          {children(close)}
        </div>,
        document.body,
      )}
    </>
  );
}

export function DraftRow({ columns, draft, onLink, onEdit, onDelete }: {
  columns: ReadonlyArray<{ key: string; sticky?: boolean }>;
  draft: DraftCreator;
  onLink?: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const menuItem = (close: () => void, text: string, run: () => void, Icon: LucideIcon, danger?: boolean) => (
    <button
      type="button" role="menuitem" onClick={() => { close(); run(); }}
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
          <div className="flex items-center gap-2">
            <button
              type="button" aria-label={ROW_LINK} title={ROW_LINK} disabled={!onLink}
              onClick={onLink} className={ACT}
            >
              <Plus className="h-4 w-4" aria-hidden />
            </button>
            <RowActionMenu label={`More actions for ${draft.name}`} menuLabel={`Actions for ${draft.name}`} estHeight={80}>
              {(close) => (
                <>
                  {menuItem(close, "Edit", onEdit, Pencil)}
                  {menuItem(close, "Delete", onDelete, Trash2, true)}
                </>
              )}
            </RowActionMenu>
          </div>
        );
      default:
        return null;
    }
  };
  return (
    <tr className={cn(HB_TABLE.row, ROW_HOVER)}>
      {columns.map((c) => (
        <td key={c.key} className={cn(HB_TABLE.td, c.sticky && STICKY_ROW)}>{cell(c.key)}</td>
      ))}
    </tr>
  );
}
