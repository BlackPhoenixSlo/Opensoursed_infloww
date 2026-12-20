"use client";


import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { POPUP_Z, useHydrated, usePopupDismiss, usePortalOwner } from "@/hooks/usePopupDismiss";
import { anchorPanel, type PopoverCoords } from "@/lib/anchorPanel";
import { MP } from "@/lib/messagesPro";
import { useInNativeShell } from "@/lib/nativeShell";
import { cn } from "@/lib/utils";
import { useInflowwPalette } from "./InflowwPalette";
import { MENU_ITEM, MENU_PANEL } from "./MenuParts";

type Anchor = Pick<DOMRect, "top" | "bottom" | "left" | "right">;

function place(a: Anchor, panel: HTMLElement | null): PopoverCoords {
  const box = panel?.getBoundingClientRect();
  const size = { width: box?.width || 180, height: box?.height || 44 };
  return anchorPanel(a, size, { width: window.innerWidth, height: window.innerHeight });
}

const samePlace = (a: PopoverCoords, b: PopoverCoords) =>
  a.top === b.top && a.bottom === b.bottom && a.left === b.left;

export function OpenInNewWindowMenu({ href, children }: { href: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLElement | null>(null);
  const hydrated = useHydrated();
  const palette = useInflowwPalette();
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  usePopupDismiss(ref, open, close, { extraRefs: [panelRef] });
  const [at, setAt] = useState<PopoverCoords>({ top: 0, left: 0, maxHeight: 0 });
  const anchorRef = useRef<Anchor | null>(null);
  const inShell = useInNativeShell();
  usePortalOwner(panelRef, ref, open);

  useLayoutEffect(() => {
    if (!open || !anchorRef.current) return;
    const next = place(anchorRef.current, panelRef.current);
    setAt((prev) => (samePlace(prev, next) ? prev : next));
  }, [open]);

  useEffect(() => {
    if (!open) return;
    // Capture: scroll does not bubble.
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [open, close]);
  if (inShell) return <>{children}</>;
  const panel = open ? (
    <section
      ref={panelRef}
      aria-label="Context menu"
      style={{ ...palette, top: at.top, bottom: at.bottom, left: at.left }}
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
        anchorRef.current = child.getBoundingClientRect();
        setAt(place(anchorRef.current, panelRef.current));
        setOpen(true);
      }}
    >
      {children}
      {panel && (hydrated ? createPortal(panel, document.body) : panel)}
    </div>
  );
}
