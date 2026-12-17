"use client";

import type { RefObject } from "react";
import * as Dialog from "@radix-ui/react-dialog";

import Sidebar from "@/components/shell/Sidebar";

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
  return (
    <Dialog.Root open={open} onOpenChange={(next) => { if (!next) onClose(); }}>
      <Dialog.Portal forceMount>
        <Dialog.Overlay ref={backdropRef} data-track="dialog-backdrop" className="pop-backdrop lg:hidden fixed inset-0 z-40 bg-black/50" />
        <Dialog.Content
          ref={drawerRef}
          id={id}
          aria-describedby={undefined}
          className="sheet-left lg:hidden fixed inset-y-0 left-0 z-50 flex max-w-[85vw] outline-none before:absolute before:inset-y-0 before:right-full before:w-32 before:bg-chrome"
        >
          <Dialog.Title className="sr-only">Menu</Dialog.Title>
          <Sidebar
            className="flex h-dvh pt-[max(0.75rem,env(safe-area-inset-top))] pb-[max(1rem,env(safe-area-inset-bottom))]"
            onNavigate={onClose}
          />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
