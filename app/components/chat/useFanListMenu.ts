"use client";

import { useCallback, useId, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from "react";

import { usePopupDismiss, type PopupDismissOptions } from "@/hooks/usePopupDismiss";

const MENU_GAP_PX = 4;
const VIEWPORT_MARGIN_PX = 12;
const MIN_USABLE_MENU_PX = 120;

function spaceBetween(start: number, end: number): number {
  const withMargin = Math.floor(end - start - MENU_GAP_PX - VIEWPORT_MARGIN_PX);
  if (withMargin > 0) return withMargin;
  return Math.max(0, Math.floor(end - start - MENU_GAP_PX));
}

export function menuMaxHeight(anchorBottom: number, clipBottom: number): number | null {
  if (anchorBottom <= 0 || clipBottom <= 0) return null;
  return spaceBetween(anchorBottom, clipBottom);
}

export function menuPlacement(
  anchorTop: number,
  anchorBottom: number,
  clipTop: number,
  clipBottom: number,
): { side: "down" | "up"; maxHeight: number } | null {
  const down = menuMaxHeight(anchorBottom, clipBottom);
  if (down === null) return null;
  const up = anchorTop > clipTop ? spaceBetween(clipTop, anchorTop) : 0;
  if (down < MIN_USABLE_MENU_PX && up > down) return { side: "up", maxHeight: up };
  return { side: "down", maxHeight: down };
}

export function useMenuStyle<T extends HTMLElement>(ref: RefObject<T | null>, open: boolean): CSSProperties | undefined {
  const [style, setStyle] = useState<CSSProperties | undefined>(undefined);
  useLayoutEffect(() => {
    if (!open) return;
    const measure = () => {
      const el = ref.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      if (rect.height <= 0) {
        setStyle(undefined);
        return;
      }
      const chat = el.closest(".h-chat")?.getBoundingClientRect();
      const vv = window.visualViewport;
      const viewTop = vv ? vv.offsetTop : 0;
      const viewBottom = vv ? vv.offsetTop + vv.height : window.innerHeight;
      const clipTop = chat && chat.height > 0 ? Math.max(chat.top, viewTop) : viewTop;
      const clipBottom = chat && chat.height > 0 ? Math.min(chat.bottom, viewBottom) : viewBottom;
      const canFlipUp = getComputedStyle(el).position !== "static";
      const placed = canFlipUp
        ? menuPlacement(rect.top, rect.bottom, clipTop, clipBottom)
        : (() => {
            const down = menuMaxHeight(rect.bottom, clipBottom);
            return down === null ? null : { side: "down" as const, maxHeight: down };
          })();
      if (placed === null) {
        setStyle(undefined);
        return;
      }
      const maxHeight = `min(72vh, ${placed.maxHeight}px)`;
      setStyle(placed.side === "up"
        ? { maxHeight, top: "auto", bottom: "100%", marginTop: 0, marginBottom: `${MENU_GAP_PX}px` }
        : { maxHeight });
    };
    measure();
    const vv = window.visualViewport;
    window.addEventListener("resize", measure);
    vv?.addEventListener("resize", measure);
    vv?.addEventListener("scroll", measure);
    return () => {
      window.removeEventListener("resize", measure);
      vv?.removeEventListener("resize", measure);
      vv?.removeEventListener("scroll", measure);
    };
  }, [open, ref]);
  return style;
}

export function useMenuMaxHeight<T extends HTMLElement>(ref: RefObject<T | null>, open: boolean): string | undefined {
  const s = useMenuStyle(ref, open);
  return typeof s?.maxHeight === "string" ? s.maxHeight : undefined;
}

export function useFanListMenu<T extends HTMLElement>(
  onEscape?: () => void,
  opts?: Pick<PopupDismissOptions, "extraRefs">,
) {
  const [open, setOpen] = useState(false);
  const ref = useRef<T | null>(null);
  const style = useMenuStyle(ref, open);
  const close = useCallback(() => setOpen(false), []);
  usePopupDismiss(ref, open, close, {
    ...opts,
    onEscape: () => {
      setOpen(false);
      onEscape?.();
    },
  });
  const id = useId();
  const menuProps: { id: string; style?: CSSProperties } = style ? { id, style } : { id };
  return {
    open,
    setOpen,
    ref,
    triggerProps: {
      onClick: () => setOpen((v) => !v),
      "aria-expanded": open,
      "aria-controls": open ? id : undefined,
    },
    menuProps,
  };
}
