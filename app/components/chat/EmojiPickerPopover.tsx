"use client";

import { useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { loadFavourites } from "@/lib/emojiFavourites";
import { cn } from "@/lib/utils";
import { CATEGORIES } from "./emojiData";
import { placeEmojiPopover, type PopoverCoords } from "./emojiPopover";
import { emojiPickerReducer, filterEmojis, initialPickerState, tabEmojis } from "./emojiPickerReducer";
import { loadRecents, pushRecent, subscribeRecents } from "./emojiRecents";
import { useInflowwPalette } from "./InflowwPalette";

function tabClass(active: boolean) {
  return cn(
    "px-3 py-2 md:px-2 md:py-1 rounded-md text-xl md:text-base shrink-0",
    active ? "bg-bg-elev-1" : "hover:bg-bg-elev-1/50",
  );
}

export function EmojiPickerPopover({
  anchorRef,
  containerRef,
  align,
  messagesPro,
  savedTab,
  onTabChange,
  onInsert,
  onClose,
}: {
  anchorRef: React.RefObject<HTMLButtonElement | null>;
  containerRef: React.RefObject<HTMLDivElement | null>;
  align: "left" | "right";
  messagesPro?: boolean;
  savedTab: string | null;
  onTabChange: (tab: string) => void;
  onInsert: (e: string) => void;
  onClose: () => void;
}) {
  const palette = useInflowwPalette();
  const [state, dispatch] = useReducer(
    emojiPickerReducer,
    savedTab,
    (t) => ({ ...initialPickerState, ...(t ? { tab: t } : {}) }),
  );
  const { tab, search, recents, favourites } = state;
  const popRef = useRef<HTMLDivElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const [coords, setCoords] = useState<PopoverCoords | null>(null);

  useEffect(() => {
    onTabChange(tab);
  }, [tab, onTabChange]);

  useEffect(() => {
    dispatch({ type: "opened", recents: loadRecents(), favourites: messagesPro ? loadFavourites() : [] });
    const t = setTimeout(() => searchInputRef.current?.focus(), 50);
    const unsub = subscribeRecents(() => dispatch({ type: "recentsRefreshed", recents: loadRecents() }));
    return () => { clearTimeout(t); unsub(); };
  }, [messagesPro]);

  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      const t = e.target as Node;
      if (containerRef.current?.contains(t)) return;
      if (popRef.current?.contains(t)) return;
      onClose();
    };
    window.addEventListener("pointerdown", onClick);
    return () => window.removeEventListener("pointerdown", onClick);
  }, [containerRef, onClose]);

  useLayoutEffect(() => {
    const update = () => {
      const r = anchorRef.current?.getBoundingClientRect();
      if (!r) return;
      setCoords(placeEmojiPopover(r, { width: window.innerWidth, height: window.innerHeight }, align));
    };
    update();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [anchorRef, align]);

  const filtered = useMemo(() => filterEmojis(search), [search]);

  function pick(e: string) {
    pushRecent(e);
    onInsert(e);
    onClose();
  }

  const gridEmojis = tabEmojis(state);

  if (!coords || typeof document === "undefined") return null;

  return createPortal(
    <div
      ref={popRef}
      data-emoji-popover
      style={{
        ...palette,
        position: "fixed",
        top: coords.top,
        bottom: coords.bottom,
        right: coords.right,
        left: coords.left,
        maxHeight: coords.maxHeight,
      }}
      className={cn(
        "z-[60] flex flex-col",
        "bg-panel border border-border rounded-xl shadow-lg",
        "w-96 max-w-[90vw]",
      )}
    >
      <div className="p-2 border-b border-border">
        <input
          ref={searchInputRef}
          type="text"
          value={search}
          onChange={(e) => dispatch({ type: "searchSet", search: e.target.value })}
          placeholder="Search emoji…"
          className="w-full bg-bg border border-border rounded-md px-2 py-1 text-base md:text-xs placeholder:text-muted focus:outline-none focus:border-accent"
        />
      </div>

      {search.trim() ? (
        <div className="p-2 flex-1 min-h-0 overflow-y-auto">
          {filtered.length === 0 ? (
            <div className="text-xs text-fg-dim text-center py-6">
              No emoji match &ldquo;{search}&rdquo;.
            </div>
          ) : (
            <div className="grid grid-cols-6 md:grid-cols-8 gap-1">
              {filtered.map((e) => (
                <EmojiBtn key={e} emoji={e} onClick={pick} />
              ))}
            </div>
          )}
        </div>
      ) : (
        <>
          <div className="flex items-center gap-1 px-2 pt-2 overflow-x-auto scrollbar-thin">
            {favourites.length > 0 && (
              <button
                type="button"
                onClick={() => dispatch({ type: "tabSet", tab: "favourites" })}
                aria-pressed={tab === "favourites"}
                aria-label="Favourites"
                className={tabClass(tab === "favourites")}
                title="Favourites"
              >
                ⭐
              </button>
            )}
            {recents.length > 0 && (
              <button
                type="button"
                onClick={() => dispatch({ type: "tabSet", tab: "recents" })}
                className={tabClass(tab === "recents")}
                title="Recent"
              >
                🕘
              </button>
            )}
            {CATEGORIES.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => dispatch({ type: "tabSet", tab: c.id })}
                className={tabClass(tab === c.id)}
                title={c.id}
              >
                {c.label}
              </button>
            ))}
          </div>
          <div className="p-2 flex-1 min-h-0 overflow-y-auto">
            <div className="grid grid-cols-6 md:grid-cols-8 gap-1">
              {gridEmojis.map((e, i) => (
                <EmojiBtn key={`${e}-${i}`} emoji={e} onClick={pick} />
              ))}
            </div>
          </div>
        </>
      )}
    </div>,
    document.body,
  );
}

function EmojiBtn({ emoji, onClick }: { emoji: string; onClick: (e: string) => void }) {
  return (
    <button
      type="button"
      onClick={() => onClick(emoji)}
      title={`Insert ${emoji}`}
      className="w-11 h-11 md:w-7 md:h-7 grid place-items-center rounded-md hover:bg-bg-elev-1 text-2xl md:text-base"
    >
      {emoji}
    </button>
  );
}
