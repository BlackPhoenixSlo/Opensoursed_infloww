"use client";

import { EllipsisVertical, Pencil, Plus, Trash2, type LucideIcon } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { HB_TABLE } from "@/components/ui/infloww";
import { menuKeys } from "@/components/ui/Menu";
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
export const ROW_HOVER = "group hover:bg-[#1f1f1f] [html[data-theme=light]_&]:hover:bg-[#f5f5f5]";
export const STICKY = cn(
  "sticky right-0 z-10 bg-panel border-l border-[#2c2c2c] [html[data-theme=light]_&]:border-black/[.09]",
);
export const STICKY_ROW = cn(
  STICKY,
  "group-hover:bg-[#1f1f1f] [html[data-theme=light]_&]:group-hover:bg-[#f5f5f5]",
);

export function RowActionMenu({ label, menuLabel, children }: {
  label: string;
  menuLabel: string;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState<DOMRect | null>(null);
  const [flip, setFlip] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const close = useCallback(() => setOpen(false), []);

  useEffect(() => {
    if (!open) return;
    const onDown = (ev: MouseEvent) => {
      const target = ev.target as Node;
      if (!triggerRef.current?.contains(target) && !panelRef.current?.contains(target)) {
        setOpen(false);
      }
    };
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    const onScroll = (ev: Event) => {
      if (!(ev.target instanceof Node) || !panelRef.current?.contains(ev.target)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open]);

  useLayoutEffect(() => {
    if (!open || !anchor || !panelRef.current) return;
    const vh = window.innerHeight;
    const rect = panelRef.current.getBoundingClientRect();
    const h = rect.height || 200;
    const overflows = rect.bottom > vh || anchor.bottom + 4 + h > vh;
    setFlip(overflows && anchor.top > vh - anchor.bottom);
  }, [open, anchor]);

  const toggle = (e: React.MouseEvent<HTMLButtonElement>) => {
    if (!open) {
      setFlip(false);
      setAnchor(e.currentTarget.getBoundingClientRect());
    }
    setOpen((o) => !o);
  };

  const right = anchor ? Math.max(8, window.innerWidth - anchor.right) : 8;
  const style = anchor
    ? flip
      ? { bottom: Math.max(8, window.innerHeight - anchor.top + 4), right }
      : { top: anchor.bottom + 4, right }
    : undefined;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={toggle}
        className={ACT}
      >
        <EllipsisVertical className="h-4 w-4" aria-hidden />
      </button>
      {open && anchor && createPortal(
        <div
          ref={panelRef}
          role="menu"
          aria-label={menuLabel}
          data-side={flip ? "top" : "bottom"}
          className={MENU_BOX}
          style={style}
          onKeyDown={(e) => menuKeys(e, () => { setOpen(false); triggerRef.current?.focus(); })}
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
              type="button" aria-label={ROW_LINK} title={onLink ? ROW_LINK : NOT_WIRED} disabled={!onLink}
              onClick={onLink} className={ACT}
            >
              <Plus className="h-4 w-4" aria-hidden />
            </button>
            <RowActionMenu label={`More actions for ${draft.name}`} menuLabel={`Actions for ${draft.name}`}>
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
