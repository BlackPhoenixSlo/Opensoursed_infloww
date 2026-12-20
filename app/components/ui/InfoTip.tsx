"use client";


import { useEffect, useId, useLayoutEffect, useRef, useState, type HTMLAttributes, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Info } from "lucide-react";

import { cn } from "@/lib/utils";

const GAP = 6;
const EDGE = 8;

export function placeTip(
  trigger: Pick<DOMRect, "top" | "bottom" | "left" | "width">,
  tip: Pick<DOMRect, "width" | "height">,
  viewportWidth: number,
): { left: number; top: number } {
  const above = trigger.top - GAP - tip.height;
  const top = above >= EDGE ? above : trigger.bottom + GAP;
  const centred = trigger.left + trigger.width / 2 - tip.width / 2;
  const left = Math.max(EDGE, Math.min(centred, viewportWidth - EDGE - tip.width));
  return { left, top };
}

export function useAnchoredTip<T extends HTMLElement>(text: ReactNode) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<T>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const id = useId();

  // Measured before paint so the tip never flashes at 0,0; it renders hidden until placed.
  useLayoutEffect(() => {
    if (!open) return;
    const el = tipRef.current;
    const t = triggerRef.current?.getBoundingClientRect();
    if (!el || !t) return;
    const { left, top } = placeTip(t, el.getBoundingClientRect(), window.innerWidth);
    Object.assign(el.style, { left: `${left}px`, top: `${top}px`, visibility: "visible" });
  }, [open, text]);

  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    const outside = (e: PointerEvent) => { if (!triggerRef.current?.contains(e.target as Node)) close(); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", esc);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", esc);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
  }, [open]);

  const triggerProps = {
    "aria-describedby": open ? id : undefined,
    onPointerEnter: (e: ReactPointerEvent) => { if (e.pointerType !== "touch") setOpen(true); },
    onPointerLeave: (e: ReactPointerEvent) => { if (e.pointerType !== "touch") setOpen(false); },
    onFocus: () => setOpen(true),
    onBlur: () => setOpen(false),
  };
  const tip = open && createPortal(
    <div
      ref={tipRef}
      id={id}
      role="tooltip"
      style={{ left: 0, top: 0, visibility: "hidden" }}
      className="pointer-events-none fixed z-[2000] max-w-[min(280px,calc(100vw-16px))] whitespace-normal break-words rounded-md bg-[#424242] px-2.5 py-1.5 text-left text-[12px] font-normal leading-[18px] text-white shadow-lg"
    >
      {text}
    </div>,
    document.body,
  );
  return { triggerRef, triggerProps, tip, show: () => setOpen(true) };
}

export function InfoTip({
  text, label, icon, iconClassName = "h-3.5 w-3.5", className, ...rest
}: Omit<HTMLAttributes<HTMLSpanElement>, "children" | "title"> & {
  text: string;
  label?: string;
  icon?: ReactNode;
  iconClassName?: string;
}) {
  const { triggerRef, triggerProps, tip, show } = useAnchoredTip<HTMLSpanElement>(text);
  return (
    <span
      ref={triggerRef}
      role="img"
      aria-label={label ?? text}
      tabIndex={0}
      data-info-tip=""
      {...rest}
      {...triggerProps}
      className={cn("inline-flex shrink-0 cursor-help items-center rounded-full outline-none focus-visible:ring-2 focus-visible:ring-accent/40", className)}
      onClick={show}
    >
      {icon ?? <Info className={iconClassName} aria-hidden />}
      {tip}
    </span>
  );
}
