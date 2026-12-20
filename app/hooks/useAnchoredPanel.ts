"use client";

import { type CSSProperties, type Dispatch, type RefObject, type SetStateAction, useEffect, useLayoutEffect, useState } from "react";

import { anchorPanel } from "@/lib/anchorPanel";

const MEASURING: CSSProperties = { left: 8, top: 8, visibility: "hidden", maxWidth: "calc(100vw - 16px)" };

export function useAnchoredPanel(
  open: boolean,
  setOpen: Dispatch<SetStateAction<boolean>>,
  triggerRef: RefObject<HTMLElement | null>,
  panelRef: RefObject<HTMLElement | null>,
  align: "left" | "right",
  fallback: { width: number; height: number },
): CSSProperties {
  const [style, setStyle] = useState<CSSProperties | null>(null);
  const { width: fallbackW, height: fallbackH } = fallback;

  useEffect(() => {
    if (!open) return;
    const onScroll = (ev: Event) => {
      if (ev.target instanceof Node && panelRef.current?.contains(ev.target)) return;
      setOpen(false);
    };
    window.addEventListener("scroll", onScroll, true);
    return () => window.removeEventListener("scroll", onScroll, true);
  }, [open, setOpen, panelRef]);

  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const trigger = triggerRef.current;
      const panel = panelRef.current;
      if (!trigger || !panel) return;
      const vp = { width: window.innerWidth, height: window.innerHeight };
      const pr = panel.getBoundingClientRect();
      const panelW = Math.min(pr.width || fallbackW, Math.max(0, vp.width - 16));
      const panelH = Math.min(Math.max(pr.height, panel.scrollHeight) || fallbackH, Math.max(0, vp.height - 16));
      const coords = anchorPanel(trigger.getBoundingClientRect(), { width: panelW, height: panelH }, vp, align, 8);
      setStyle({
        top: coords.top,
        bottom: coords.bottom,
        left: coords.left,
        right: coords.right,
        maxWidth: "calc(100vw - 16px)",
        maxHeight: Math.max(0, Math.min(vp.height - 16, coords.maxHeight)),
      });
    };
    place();
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("resize", place);
      setStyle(null);
    };
  }, [open, triggerRef, panelRef, align, fallbackW, fallbackH]);

  return style ?? MEASURING;
}
