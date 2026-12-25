"use client";


import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";

import type { VaultMedia } from "@/lib/relay";
import { VAULT_TILE_CSS_PX, proxyImage, proxyMediaThumb, thumbWidth, withThumbParams } from "@/lib/mediaUrl";
import { HOVER_DELAY_MS } from "@/hooks/useHoverPreview";

export const KEYBOARD_HINT = "Shift-click for a range · arrows to move";

type WithId = { id: number | string };

export function rangeBetween<T extends WithId>(items: T[], anchorId: number | string | null, targetId: number | string): T[] {
  const a = items.findIndex((m) => m.id === anchorId);
  const b = items.findIndex((m) => m.id === targetId);
  if (anchorId == null || a < 0 || b < 0) return [];
  return items.slice(Math.min(a, b), Math.max(a, b) + 1);
}

export function tileIndex<T extends WithId>(items: T[], tileId: string | null | undefined): number {
  return tileId == null ? -1 : items.findIndex((m) => String(m.id) === tileId);
}

export function moveIndex(idx: number | null, key: string, cols: number, len: number): number | null {
  if (len === 0) return null;
  const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -cols, ArrowDown: cols }[key];
  if (step === undefined) return null;
  if (idx == null) return 0;
  return Math.max(0, Math.min(len - 1, idx + step));
}

export function gridColumnCount(grid: HTMLElement | null): number {
  if (!grid) return 1;
  const tracks = window.getComputedStyle(grid).gridTemplateColumns?.trim();
  if (tracks && tracks !== "none") return tracks.split(/\s+/).length;
  const tiles = Array.from(grid.children) as HTMLElement[];
  if (tiles.length === 0) return 1;
  const top = tiles[0].offsetTop;
  return Math.max(1, tiles.filter((t) => t.offsetTop === top).length);
}

export function useGridSelection<T extends WithId>(opts: {
  items: T[];
  renderedCount?: number;
  onEnsureIndex?: (index: number) => void;
  toggle: (m: T) => void;
  addMany: (ms: T[]) => void;
  attach: (focused: T | undefined) => void;
}) {
  const { items, renderedCount = items.length, onEnsureIndex, toggle, addMany, attach } = opts;
  const gridRef = useRef<HTMLDivElement | null>(null);
  const [anchorId, setAnchorId] = useState<number | string | null>(null);
  const pendingFocusIdRef = useRef<number | string | null>(null);

  const focusTile = (m: T, index: number) => {
    const el = gridRef.current?.querySelector<HTMLElement>(`[data-tile-id="${m.id}"]`);
    if (el) {
      pendingFocusIdRef.current = null;
      el.focus();
      return;
    }
    if (onEnsureIndex) {
      pendingFocusIdRef.current = m.id;
      onEnsureIndex(index);
    }
  };

  useLayoutEffect(() => {
    const id = pendingFocusIdRef.current;
    if (id == null) return;
    const el = gridRef.current?.querySelector<HTMLElement>(`[data-tile-id="${id}"]`);
    if (!el) return;
    pendingFocusIdRef.current = null;
    el.focus();
  }, [renderedCount, items]);

  const onTileClick = (m: T, e: MouseEvent) => {
    const range = e.shiftKey ? rangeBetween(items, anchorId, m.id) : [];
    if (range.length > 0) addMany(range);
    else {
      toggle(m);
      setAnchorId(m.id);
    }
  };

  const onGridKeyDown = (e: KeyboardEvent) => {
    const tileId = (e.target as HTMLElement).closest("[data-tile-id]")?.getAttribute("data-tile-id");
    const idx = tileIndex(items, tileId);
    const focused = idx >= 0 ? items[idx] : undefined;
    const from = items.some((m) => m.id === anchorId) ? anchorId : focused?.id ?? null;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "a") {
      e.preventDefault();
      addMany(items);
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const next = moveIndex(idx >= 0 ? idx : null, e.key, gridColumnCount(gridRef.current), items.length);
    if (next != null) {
      e.preventDefault();
      if (e.shiftKey && from != null) {
        addMany(rangeBetween(items, from, items[next].id));
        setAnchorId(from);
      }
      focusTile(items[next], next);
    } else if (e.key === " " && focused) {
      e.preventDefault();
      if (e.shiftKey && from != null) addMany(rangeBetween(items, from, focused.id));
      else {
        toggle(focused);
        setAnchorId(focused.id);
      }
    } else if (e.key === "Enter") {
      e.preventDefault();
      attach(focused);
    }
  };

  const onGridKeyUp = (e: KeyboardEvent) => {
    if (e.key === " ") e.preventDefault();
  };

  return { gridRef, onTileClick, onGridKeyDown, onGridKeyUp };
}

function photoHoverThumb(m: VaultMedia, accountId: string | null): string {
  if (m._thumb) return withThumbParams(m._thumb, thumbWidth(VAULT_TILE_CSS_PX), "cover");
  return proxyMediaThumb(m, accountId, m.id, VAULT_TILE_CSS_PX, "cover");
}

export function photoPreviewSrc(m: VaultMedia, accountId: string | null): string {
  return proxyImage(m.files?.preview?.url || m.files?.full?.url, accountId, m.id, thumbWidth(PANEL), "contain") || photoHoverThumb(m, accountId);
}

const PANEL = 420;

export function usePhotoHover() {
  const [shown, setShown] = useState<{ media: VaultMedia; left: number; top: number } | null>(null);
  const timer = useRef<number | null>(null);
  const clear = useCallback(() => {
    if (timer.current != null) window.clearTimeout(timer.current);
    timer.current = null;
  }, []);
  useEffect(() => clear, [clear]);
  const start = useCallback((media: VaultMedia, tile: HTMLElement) => {
    clear();
    timer.current = window.setTimeout(() => {
      timer.current = null;
      const r = tile.getBoundingClientRect();
      const fitsRight = r.right + 8 + PANEL <= window.innerWidth;
      setShown({
        media,
        left: Math.max(8, fitsRight ? r.right + 8 : r.left - 8 - PANEL),
        top: Math.max(8, Math.min(r.top, window.innerHeight - PANEL - 8)),
      });
    }, HOVER_DELAY_MS);
  }, [clear]);
  const close = useCallback(() => {
    clear();
    setShown(null);
  }, [clear]);
  return { shown, start, close };
}

export function PhotoHoverPanel({
  media, left, top, accountId, blurCls,
}: { media: VaultMedia; left: number; top: number; accountId: string | null; blurCls: string }) {
  const thumb = photoHoverThumb(media, accountId);
  return (
    <div
      aria-hidden
      className="fixed z-[70] pointer-events-none rounded-md overflow-hidden border border-border bg-black shadow-2xl"
      style={{ left, top, width: PANEL, height: PANEL }}
    >
      <img
        src={photoPreviewSrc(media, accountId)}
        alt="Photo preview"
        decoding="async"
        onError={(e) => {
          if (thumb && e.currentTarget.getAttribute("src") !== thumb) e.currentTarget.src = thumb;
        }}
        className={`w-full h-full object-contain ${blurCls}`}
      />
    </div>
  );
}
