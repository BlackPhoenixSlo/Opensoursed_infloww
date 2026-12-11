"use client";

import { useEffect, useRef, type RefObject } from "react";

import { LG, useIsDesktop } from "@/hooks/useIsDesktop";
import { notInGhost } from "@/hooks/layerMarks";
import type { SwipeDir } from "@/hooks/swipeGesture";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";

export type { SwipeDir } from "@/hooks/swipeGesture";

export const swipeRuntimeMod = lazyModule(() => import("./useSwipeRuntime"));

function isNarrowViewport(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && typeof LG === "string" && !window.matchMedia(LG).matches;
}

if (isNarrowViewport()) preloadQuietly(swipeRuntimeMod);

// iOS edge-back zone is ~20px, Android's about as wide.
export const OS_EDGE_PX = 24;
const DIALOGS = "[role='dialog'], [aria-modal='true']";
export const OPEN_DIALOG = notInGhost(DIALOGS);
const IGNORE = "input, textarea, select, [contenteditable=''], [contenteditable='true'], [data-no-swipe]";

export function startsInIgnored(target: EventTarget | null, root: Element | null): boolean {
  let el = target instanceof Element ? target : null;
  if (el?.closest(IGNORE)) return true;
  for (; el; el = el.parentElement) {
    if (el.scrollWidth > el.clientWidth + 1 && /auto|scroll/.test(getComputedStyle(el).overflowX)) return true;
    if (el === root) break;
  }
  return false;
}

export interface SwipeOptions {
  enabled: boolean;
  dir: SwipeDir;
  onSwipe: () => void;
  sheet?: { panel: RefObject<HTMLElement | null>; backdrop?: RefObject<HTMLElement | null>; onLetGo?: () => void };
  dismissAt?: number;
  edgeGuard?: number;
  ignoreWhile?: string;
}

export function useSwipe(target: RefObject<HTMLElement | null> | null, {
  enabled, dir, onSwipe, sheet, dismissAt, edgeGuard = 0, ignoreWhile,
}: SwipeOptions) {
  const panelRef = sheet?.panel, backdrop = sheet?.backdrop, onLetGo = sheet?.onLetGo;
  const onSwipeRef = useRef(onSwipe);
  const onLetGoRef = useRef(onLetGo);
  useEffect(() => { onSwipeRef.current = onSwipe; onLetGoRef.current = onLetGo; });
  const isDesktop = useIsDesktop();
  useEffect(() => {
    if (!isDesktop && isNarrowViewport()) preloadQuietly(swipeRuntimeMod);
  }, [isDesktop]);
  const active = enabled && !isDesktop;
  const mod = useLazyModule(swipeRuntimeMod, active);

  useEffect(() => {
    if (!active || !mod) return;
    const root: HTMLElement | Document | null = target ? target.current : document;
    if (!root) return;
    return mod.attachSwipe({ root, dir, panelRef, backdrop, onSwipeRef, onLetGoRef, dismissAt, edgeGuard, ignoreWhile });
  }, [active, mod, target, dir, panelRef, backdrop, dismissAt, edgeGuard, ignoreWhile]);
}
