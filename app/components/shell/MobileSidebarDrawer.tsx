"use client";

import { useEffect, useId, type RefObject } from "react";
import { createPortal } from "react-dom";

import Sidebar from "@/components/shell/Sidebar";
import { useModalFocus } from "@/components/ui/ifModal";

// Rendered before the drawer so its cleanup runs while drawerRef is still attached (focus goes back to the opener).
function DrawerTrap({ drawerRef, backdropRef, onClose }: {
  drawerRef: RefObject<HTMLDivElement | null>; backdropRef: RefObject<HTMLDivElement | null>; onClose: () => void;
}) {
  useModalFocus(drawerRef, onClose);
  useEffect(() => {
    const backdrop = backdropRef.current;
    if (!backdrop) return;
    const stop = (e: WheelEvent) => e.preventDefault();
    backdrop.addEventListener("wheel", stop, { passive: false });
    return () => backdrop.removeEventListener("wheel", stop);
  }, [backdropRef]);
  return null;
}

export default function MobileSidebarDrawer({
  id,
  open,
  drawerRef,
  backdropRef,
  onClose,
}: {
  id: string;
  open: boolean;
  drawerRef: RefObject<HTMLDivElement | null>;
  backdropRef: RefObject<HTMLDivElement | null>;
  onClose: () => void;
}) {
  const titleId = useId();
  if (typeof document === "undefined") return null;
  const state = open ? "open" : "closed";
  return createPortal(
    <>
      {open && <DrawerTrap drawerRef={drawerRef} backdropRef={backdropRef} onClose={onClose} />}
      <div
        ref={backdropRef}
        aria-hidden="true"
        data-track="dialog-backdrop"
        data-state={state}
        onClick={open ? onClose : undefined}
        className="pop-backdrop lg:hidden fixed inset-0 z-40 bg-black/50 overscroll-contain touch-none"
      />
      <div
        ref={drawerRef}
        id={id}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        data-state={state}
        className="sheet-left lg:hidden fixed inset-y-0 left-0 z-50 flex max-w-[85vw] outline-none overscroll-contain touch-none overflow-y-auto before:absolute before:inset-y-0 before:right-full before:w-32 before:bg-chrome"
      >
        <h2 id={titleId} className="sr-only">Menu</h2>
        <Sidebar
          className="flex h-dvh pt-[max(0.75rem,env(safe-area-inset-top))] pb-[max(1rem,env(safe-area-inset-bottom))]"
          onNavigate={onClose}
        />
      </div>
    </>,
    document.body,
  );
}
