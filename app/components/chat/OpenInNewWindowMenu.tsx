"use client";


import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { POPUP_Z, useHydrated, usePortalOwner } from "@/hooks/usePopupDismiss";
import { MP } from "@/lib/messagesPro";
import { useInNativeShell } from "@/lib/nativeShell";
import { cn } from "@/lib/utils";
import { useInflowwPalette } from "./InflowwPalette";
import { MENU_ITEM, MENU_PANEL } from "./MenuParts";
import { useFanListMenu } from "./useFanListMenu";

const MARGIN = 8;

function clampCoords(left: number, top: number, w: number, h: number) {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  return {
    left: Math.max(MARGIN, Math.min(left, Math.max(MARGIN, vw - w - MARGIN))),
    top: Math.max(MARGIN, Math.min(top, Math.max(MARGIN, vh - h - MARGIN))),
  };
}

export function OpenInNewWindowMenu({ href, children }: { href: string; children: ReactNode }) {
  const panelRef = useRef<HTMLElement | null>(null);
  const hydrated = useHydrated();
  const palette = useInflowwPalette();
  const { open, setOpen, ref, menuProps } = useFanListMenu<HTMLDivElement>(undefined, { extraRefs: [panelRef] });
  const [at, setAt] = useState({ top: 0, left: 0 });
  const anchorRef = useRef<{ left: number; top: number; bottom: number } | null>(null);
  const inShell = useInNativeShell();
  usePortalOwner(panelRef, ref, open);

  useLayoutEffect(() => {
    if (!open || !panelRef.current || !anchorRef.current) return;
    const { width, height } = panelRef.current.getBoundingClientRect();
    const w = width > 0 ? width : 180;
    const h = height > 0 ? height : 44;
    const a = anchorRef.current;
    const fitsBelow = a.bottom + h + MARGIN <= window.innerHeight;
    const rawTop = fitsBelow ? a.bottom : a.top - h;
    const next = clampCoords(a.left, rawTop, w, h);
    setAt((prev) => (prev.left === next.left && prev.top === next.top ? prev : next));
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    // Capture: scroll does not bubble.
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [open, setOpen]);
  if (inShell) return <>{children}</>;
  const panel = open ? (
    <section
      {...menuProps}
      ref={panelRef}
      aria-label="Context menu"
      style={{ ...palette, ...menuProps.style, top: at.top, left: at.left }}
      className={cn(MENU_PANEL, MP.ours.OpenInNewWindowMenu.place, "fixed", POPUP_Z)}
    >
      <button
        type="button"
        onClick={() => {
          setOpen(false);
          window.open(href, "_blank", "popup");
        }}
        className={MENU_ITEM}
      >
        Open in a new window
      </button>
    </section>
  ) : null;
  return (
    <div
      ref={ref}
      className="contents"
      onContextMenu={(e) => {
        e.preventDefault();
        const child = e.currentTarget.firstElementChild;
        if (!child) throw new Error("OpenInNewWindowMenu: no child element to place the menu under");
        const box = child.getBoundingClientRect();
        anchorRef.current = { left: box.left, top: box.top, bottom: box.bottom };
        setAt(clampCoords(box.left, box.bottom, 180, 44));
        setOpen(true);
      }}
    >
      {children}
      {panel && (hydrated ? createPortal(panel, document.body) : panel)}
    </div>
  );
}
