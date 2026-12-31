"use client";


import { useEffect, useLayoutEffect, useReducer, useRef, type RefObject } from "react";

import { useDragPress } from "./useDragPress";
import { DEFAULT_DOCK, onMessagesProSurface, readDock, writeDock, type DockState, type Surface } from "@/lib/moneyRailStorage";

const PANEL_W = 290;
export const ROW_H = 68;
export const HEADER_H = 38;
export const SNAP_CORNER_PX = 64;
const VIEWPORT_MARGIN = 12;
const DEFAULT_EDGE_GAP = 12;

export function railPanelBounds({
  dockY,
  onMessagesPro,
  viewportH,
}: {
  dockY: number | null;
  onMessagesPro: boolean;
  viewportH: number;
}): { edgeGap: number; maxPanelH: number | undefined; settingsMaxH: number | undefined } {
  const rawGap = dockY ?? (onMessagesPro ? 0 : DEFAULT_EDGE_GAP);
  if (viewportH <= 0) return { edgeGap: Math.max(0, rawGap), maxPanelH: undefined, settingsMaxH: undefined };
  const maxGap = Math.max(0, viewportH - HEADER_H - VIEWPORT_MARGIN);
  const edgeGap = Math.max(0, Math.min(rawGap, maxGap));
  const maxPanelH = Math.max(HEADER_H, viewportH - edgeGap - VIEWPORT_MARGIN);
  return { edgeGap, maxPanelH, settingsMaxH: Math.max(0, maxPanelH - HEADER_H) };
}

export function anchorFor(top: number, height: number, viewportH: number): "top" | "bottom" {
  return top + height / 2 > viewportH / 2 ? "bottom" : "top";
}

export function clampToViewport(
  x: number, y: number, panelH: number,
  viewportW = window.innerWidth, viewportH = window.innerHeight,
): { x: number; y: number } {
  const maxX = Math.max(0, viewportW - PANEL_W);
  const maxY = Math.max(0, viewportH - Math.min(panelH, 80));
  return {
    x: Math.min(Math.max(0, x), maxX),
    y: Math.min(Math.max(0, y), maxY),
  };
}

export interface RailDockState {
  dock: DockState;
  viewportH: number;
  mounted: boolean;
  saves: number;
}

export const initialRailDock: RailDockState = { dock: DEFAULT_DOCK, viewportH: 0, mounted: false, saves: 0 };

export type RailDockAction =
  | { type: "load"; dock: DockState; viewportH: number }
  | { type: "dragMove"; x: number; y: number; panelH: number; viewportW: number; viewportH: number }
  | { type: "drop"; rect: { left: number; top: number; bottom: number; height: number } | null; viewportH: number; snapBottomLeft: boolean }
  | { type: "resize"; viewportW: number; viewportH: number; panelH: number }
  | { type: "toggle" };

// Drag positions from the top; the anchor is decided on drop.
export function railDockReducer(state: RailDockState, a: RailDockAction): RailDockState {
  switch (a.type) {
    case "load":
      return { ...state, dock: a.dock, viewportH: a.viewportH, mounted: true };
    case "dragMove": {
      const { x, y } = clampToViewport(a.x, a.y, a.panelH, a.viewportW, a.viewportH);
      return { ...state, dock: { ...state.dock, x, y, anchor: "top" } };
    }
    case "drop": {
      let dock = state.dock;
      if (a.rect) {
        const bottomGap = a.viewportH - a.rect.bottom;
        if (a.snapBottomLeft && a.rect.left <= SNAP_CORNER_PX && bottomGap <= SNAP_CORNER_PX) {
          return { ...state, dock: { ...dock, x: null, y: null, anchor: "bottom" }, saves: state.saves + 1 };
        }
        const anchor = anchorFor(a.rect.top, a.rect.height, a.viewportH);
        dock = {
          ...dock,
          anchor,
          y: anchor === "bottom"
            ? Math.max(0, bottomGap)
            : Math.max(0, a.rect.top),
        };
      }
      return { ...state, dock, saves: state.saves + 1 };
    }
    case "resize": {
      const cur = state.dock;
      let next = state.viewportH === a.viewportH ? state : { ...state, viewportH: a.viewportH };
      if (cur.x == null || cur.y == null) return next;
      const h = a.panelH;
      // clampToViewport works in top-space: convert a bottom-anchored offset in and back out.
      const top = cur.anchor === "bottom" ? a.viewportH - cur.y - h : cur.y;
      const c = clampToViewport(cur.x, top, h, a.viewportW, a.viewportH);
      const y = cur.anchor === "bottom"
        ? Math.max(0, a.viewportH - (c.y + h))
        : c.y;
      if (c.x === cur.x && y === cur.y) return next;
      next = { ...next, dock: { ...cur, x: c.x, y }, saves: state.saves + 1 };
      return next;
    }
    case "toggle":
      return { ...state, dock: { ...state.dock, open: !state.dock.open }, saves: state.saves + 1 };
  }
}

export function useRailDock(surface: Surface) {
  const [state, dispatch] = useReducer(railDockReducer, initialRailDock);
  const { dock, mounted, viewportH, saves } = state;
  useEffect(() => {
    // Per-surface dock can't be read in first render (SSR): load in an effect keyed by surface.
    dispatch({ type: "load", dock: readDock(surface), viewportH: window.innerHeight });
  }, [surface]);

  // Keyed on `saves` alone: a surface change only loads, so it never writes the old surface's dock under the new one's key.
  useEffect(() => {
    if (saves > 0) writeDock(surface, dock);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saves]);

  const panelRef = useRef<HTMLDivElement | null>(null);

  const { onPointerDown: onHeaderPointerDown, swallowClick } = useDragPress({
    begin: () => {
      const rect = panelRef.current?.getBoundingClientRect();
      return rect ? { x: rect.left, y: rect.top } : null;
    },
    move: (o, dx, dy) => dispatch({
      type: "dragMove",
      x: o.x + dx, y: o.y + dy,
      panelH: panelRef.current?.offsetHeight ?? ROW_H,
      viewportW: window.innerWidth, viewportH: window.innerHeight,
    }),
    drop: () => {
      const r = panelRef.current?.getBoundingClientRect();
      dispatch({
        type: "drop",
        rect: r ? { left: r.left, top: r.top, bottom: r.bottom, height: r.height } : null,
        viewportH: window.innerHeight,
        snapBottomLeft: onMessagesProSurface(surface),
      });
    },
  });

  const toggle = () => {
    // The pointerup that ended a drag also lands as a click: eat it.
    if (swallowClick()) return;
    dispatch({ type: "toggle" });
  };

  useEffect(() => {
    if (!mounted) return;
    const onResize = () => dispatch({
      type: "resize",
      viewportW: window.innerWidth,
      viewportH: window.innerHeight,
      panelH: panelRef.current?.offsetHeight ?? ROW_H,
    });
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [mounted]);

  return { dock, mounted, viewportH, panelRef, swallowClick, onHeaderPointerDown, toggle };
}

export function useRailInset(panelRef: RefObject<HTMLElement | null>, covers: boolean): void {
  useLayoutEffect(() => {
    const el = panelRef.current;
    if (!covers || !el) return;
    const root = document.documentElement;
    const measure = () => root.style.setProperty("--rail-h", `${el.offsetHeight}px`);
    measure();
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    ro?.observe(el);
    return () => {
      ro?.disconnect();
      root.style.removeProperty("--rail-h");
    };
  }, [panelRef, covers]);
}
