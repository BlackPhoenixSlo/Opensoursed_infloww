"use client";

import { useEffect, useId, useLayoutEffect, useState } from "react";
import { Settings } from "lucide-react";

import { FAVOURITES_EVENT, LS_FAVOURITES_KEY, hasSavedFavourites, loadFavourites } from "@/lib/emojiFavourites";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { ROW_ICON, usePopover } from "./ComposerToolbar";
import { QUICK_EMOJIS } from "./quickEmojis";

const favPopoverMod = lazyModule(() => import("./EmojiFavouritesPopover"));

function loadQuickEmojis(): string[] {
  return hasSavedFavourites() ? loadFavourites() : [...QUICK_EMOJIS];
}

export function QuickEmojiRow({ onInsert, disabled }: { onInsert: (emoji: string) => void; disabled?: boolean }) {
  const [emojis, setEmojis] = useState<string[]>([...QUICK_EMOJIS]);
  useEffect(() => {
    const refresh = () => setEmojis(loadQuickEmojis());
    const onStorage = (e: StorageEvent) => {
      if (e.key == null || e.key === LS_FAVOURITES_KEY) refresh();
    };
    refresh();
    window.addEventListener(FAVOURITES_EVENT, refresh);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener(FAVOURITES_EVENT, refresh);
      window.removeEventListener("storage", onStorage);
    };
  }, []);
  return (
    <div role="group" aria-label="Quick emojis" className="flex items-center min-w-0 overflow-x-auto">
      {emojis.map((e) => (
        <button
          key={e}
          type="button"
          onClick={() => onInsert(e)}
          disabled={disabled}
          title={`Insert ${e} (pick your quick emojis with the gear)`}
          className="w-7 h-7 shrink-0 grid place-items-center rounded-md text-base hover:bg-bg-elev-1 disabled:opacity-40"
        >
          {e}
        </button>
      ))}
    </div>
  );
}

export function EmojiFavouritesButton({ disabled }: { disabled?: boolean }) {
  const { open, setOpen, rootRef } = usePopover();
  const id = useId();
  const [draft, setDraft] = useState<string[]>([]);
  const [room, setRoom] = useState<number | undefined>(undefined);
  useLayoutEffect(() => {
    if (open) setRoom(Math.max(0, (rootRef.current?.getBoundingClientRect().top ?? 0) - 16));
  }, [open, rootRef]);
  const popoverMod = useLazyModule(favPopoverMod, open);
  const Popover = popoverMod?.default;

  function toggle(e: string) {
    setDraft((d) => (d.includes(e) ? d.filter((x) => x !== e) : [...d, e]));
  }

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onPointerEnter={() => preloadQuietly(favPopoverMod)}
        onFocus={() => preloadQuietly(favPopoverMod)}
        onClick={() => {
          if (!open) setDraft(loadQuickEmojis());
          setOpen(!open);
        }}
        disabled={disabled}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label="Emoji favourites"
        title="Emoji favourites"
        className={cn(ROW_ICON, open ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg")}
      >
        <Settings aria-hidden className={MP.ours.EmojiFavourites.gearIcon} />
      </button>
      {open && Popover && (
        <Popover id={id} draft={draft} maxHeight={room} onToggle={toggle} onClose={() => setOpen(false)} />
      )}
    </div>
  );
}
