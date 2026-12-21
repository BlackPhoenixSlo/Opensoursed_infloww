"use client";

import { MAX_FAVOURITES, saveFavourites } from "@/lib/emojiFavourites";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { POP_HEAD, POP_PRIMARY, POP_ROW, POP_START } from "./ComposerToolbar";
import { EMOJI_LIST } from "./EmojiBar";

const GRID = [...new Set(EMOJI_LIST)];

export default function EmojiFavouritesPopover({
  id,
  draft,
  maxHeight,
  onToggle,
  onClose,
}: {
  id: string;
  draft: string[];
  maxHeight?: number;
  onToggle: (emoji: string) => void;
  onClose: () => void;
}) {
  const full = draft.length >= MAX_FAVOURITES;
  return (
    <section
      id={id}
      aria-label="Emoji favourites"
      style={{ maxHeight }}
      className={cn(POP_START, "flex flex-col overflow-hidden")}
    >
      <div className={cn(POP_HEAD, "flex justify-between")}>
        <span>Emoji favourites</span>
        <span className="tabular-nums">{draft.length}/{MAX_FAVOURITES}</span>
      </div>
      <div
        role="group"
        aria-label="Emojis"
        className={cn(MP.ours.EmojiFavourites.grid, "grid grid-cols-8 min-h-0 overflow-y-auto")}
      >
        {GRID.map((e) => {
          const picked = draft.includes(e);
          return (
            <button
              key={e}
              type="button"
              onClick={() => onToggle(e)}
              disabled={full && !picked}
              aria-pressed={picked}
              className={cn(
                "w-7 h-7 grid place-items-center rounded-md text-base disabled:opacity-30",
                picked ? "bg-accent/15 ring-1 ring-accent/35" : "hover:bg-bg-elev-1",
              )}
            >
              {e}
            </button>
          );
        })}
      </div>
      <div className={cn(POP_ROW, "justify-end")}>
        <button
          type="button"
          onClick={onClose}
          className={cn(MP.ours.EmojiFavourites.cancel, "text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
        >
          Cancel
        </button>
        <button
          type="button"
          onClick={() => {
            saveFavourites(draft);
            onClose();
          }}
          className={cn(POP_PRIMARY, "disabled:bg-[var(--inf-idle-fill,var(--color-bg-elev-2))]")}
        >
          Save
        </button>
      </div>
    </section>
  );
}
