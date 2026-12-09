"use client";


import { useEffect, useId, useSyncExternalStore, type MouseEvent, type ReactNode } from "react";

import { DEFAULT_PLATFORM, PLATFORM_NAME, platformRow, type AccountPlatform } from "@/lib/platformTable";
import { cn } from "@/lib/utils";

export const NOT_WIRED = {
  priority: "Starring a fan needs a route to OnlyFans we don't have, so for now every fan is a priority. The Priority chip in the list shows who OnlyFans already starred.",
  pin: "Pinning a chat needs a route to OnlyFans we don't have, so your favourite scrolls like everyone else. The Pinned chip lists the chats OnlyFans already pinned.",
  rowClose: "Infloww draws this × on every row. Nobody has found out what it does, including us.",
  report: "OnlyFans' report form wants a captcha the relay cannot solve. Block works, and is quieter.",
  onlineStats: "No page counts online-fan blasts on their own yet. Mass message statistics, one row up, is real.",
  releaseForm: "OnlyFans lists no release forms to the relay. Get it signed the old-fashioned way.",
  vaultUnsend: "This history has no message id to unsend. Unsend it from the bubble in the chat instead.",
} as const;

export type NotWiredKey = keyof typeof NOT_WIRED;

const ELSEWHERE: Partial<Record<NotWiredKey, (site: string) => string>> = {
  priority: (site) => `Starring a fan needs a route to ${site} we don't have, so for now every fan is a priority.`,
  pin: (site) => `Pinning a chat needs a route to ${site} we don't have, so your favourite scrolls like everyone else.`,
};

export function notWiredText(key: NotWiredKey, platform: AccountPlatform = DEFAULT_PLATFORM): string {
  if (platformRow(platform)?.reportsNativeChatFlags) return NOT_WIRED[key];
  return ELSEWHERE[key]?.(PLATFORM_NAME[platform]) ?? NOT_WIRED[key];
}

export function notWiredTitle(key: NotWiredKey, platform?: AccountPlatform): string {
  return `not wired: ${notWiredText(key, platform)}`;
}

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

export function NotWiredButton({ why, platform, label, className, notePlace = "top-full left-0 mt-1", children }: {
  why: NotWiredKey;
  platform?: AccountPlatform;
  label?: string;
  className?: string;
  notePlace?: string;
  children: ReactNode;
}) {
  const note = useNotWiredNote();
  return (
    <span className="relative inline-flex flex-none">
      <button
        type="button"
        aria-label={label}
        aria-disabled="true"
        title={notWiredText(why, platform)}
        data-oi-reason={`not_built:${why}`}
        onClick={note.onClick}
        className={cn(className, "cursor-help")}
      >
        {children}
      </button>
      <NotWiredNote open={note.open} className={notePlace}>{notWiredText(why, platform)}</NotWiredNote>
    </span>
  );
}
