"use client";


import { useEffect, useId, useSyncExternalStore, type MouseEvent, type ReactNode } from "react";

import { cn } from "@/lib/utils";

export const NOTE_MS = 4000;

let openNote: string | null = null;
let noteTimer: ReturnType<typeof setTimeout> | null = null;
const noteListeners = new Set<() => void>();
function setOpenNote(id: string | null) {
  if (noteTimer) clearTimeout(noteTimer);
  noteTimer = id === null ? null : setTimeout(() => setOpenNote(null), NOTE_MS);
  openNote = id;
  noteListeners.forEach((l) => l());
}
function subscribeNote(l: () => void) {
  noteListeners.add(l);
  return () => { noteListeners.delete(l); };
}

export function useNotWiredNote() {
  const id = useId();
  const open = useSyncExternalStore(subscribeNote, () => openNote === id, () => false);
  useEffect(() => () => { if (openNote === id) setOpenNote(null); }, [id]);
  const show = () => setOpenNote(id);
  const onClick = (e: MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    show();
  };
  return { open, onClick, show };
}

export function useGreyTap(reason: string | undefined, code?: string) {
  const note = useNotWiredNote();
  return {
    props: reason ? { "aria-disabled": "true" as const, title: reason, "data-oi-reason": code ?? reason, onClick: note.onClick } : null,
    open: !!reason && note.open,
    show: note.show,
  };
}

export function NotWiredNote({ open, children, className }: { open: boolean; children: ReactNode; className?: string }) {
  if (!open) return null;
  return (
    <span
      role="status"
      className={cn(
        "absolute z-50 w-60 max-w-[calc(100vw-1rem)] rounded-md border border-border bg-panel px-2.5 py-1.5 text-left text-xs font-normal leading-snug whitespace-normal text-fg shadow-xl",
        className,
      )}
    >
      {children}
    </span>
  );
}
