"use client";


import { useEffect, useRef, useState, type ReactNode } from "react";

import { cn } from "@/lib/utils";
import { MP } from "@/lib/messagesPro";
import { NOT_WIRED, notWiredTitle, useGreyTap, useNotWiredNote, type NotWiredKey } from "./NotWired";

export const MENU_PANEL = cn(MP.menu.panel, "pop-menu origin-top overflow-auto overscroll-contain shadow-2xl bg-panel border-border");

export const MENU_ROW = cn(MP.menu.row, "flex w-full items-center text-left");

export const MENU_BOX = cn(MENU_PANEL, "text-fg");

export const MENU = cn(MENU_BOX, "absolute top-full");

export const MENU_ITEM = cn(MENU_ROW, "text-fg hover:bg-bg-elev-1");

export const ICON_BUTTON = cn(MP.chatHeader.iconButton, "grid place-items-center");

const MENU_NOTE = "px-3 pb-2 text-xs leading-snug text-fg-dim";

export function NotWiredMenuRow({ why, children }: { why: NotWiredKey; children: ReactNode }) {
  const note = useNotWiredNote();
  return (
    <>
      <button
        type="button"
        aria-disabled="true"
        title={notWiredTitle(why)}
        onClick={note.onClick}
        className={cn(MENU_ROW, "text-fg-dim cursor-help")}
      >
        {children}
      </button>
      {note.open && (
        <div role="status" className={MENU_NOTE}>{NOT_WIRED[why]}</div>
      )}
    </>
  );
}

export function GreyMenuRow({ reason, code, className, role, children }: {
  reason: string;
  code?: string;
  className?: string;
  role?: string;
  children: ReactNode;
}) {
  const tap = useGreyTap(reason, code);
  return (
    <>
      <button type="button" role={role} {...tap.props} className={cn(className, "opacity-40 cursor-not-allowed")}>
        {children}
      </button>
      {tap.open && <div role="status" className={MENU_NOTE}>{reason}</div>}
    </>
  );
}

export type MenuStatus = { ok: boolean; msg: string } | null;

export function useMenuStatus() {
  const [status, setStatus] = useState<MenuStatus>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (timer.current) clearTimeout(timer.current);
    };
  }, []);
  function flash(ok: boolean, msg: string) {
    if (!mounted.current) return;
    if (timer.current) clearTimeout(timer.current);
    setStatus({ ok, msg });
    timer.current = setTimeout(() => setStatus(null), 2500);
  }
  return { status, flash };
}

export function MenuStatusLine({ status }: { status: MenuStatus }) {
  if (!status) return null;
  return (
    <div className={cn(MP.ours.MenuStatusLine.root, "border-border", status.ok ? "text-ok" : "text-err")}>
      {status.ok ? "✓ " : "✗ "}{status.msg}
    </div>
  );
}
