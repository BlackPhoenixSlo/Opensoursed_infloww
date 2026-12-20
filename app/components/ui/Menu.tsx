"use client";


import {
  type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent, type ReactNode, type RefObject, useCallback,
  useEffect, useLayoutEffect, useRef, useState,
} from "react";
import { createPortal } from "react-dom";

import { useExitGhost } from "@/hooks/useExitGhost";
import { isInsidePopup, POPUP_Z, useHydrated, usePopupDismiss, usePortalOwner, type PopupDismissOptions } from "@/hooks/usePopupDismiss";

import { Button } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

export type MenuItem = {
  label: ReactNode;
  key?: string;
  onClick?: () => void;
  disabled?: boolean;
  title?: string;
  danger?: boolean;
  grey?: { code: string; onTap: () => void };
};

export type MenuTriggerProps = {
  "aria-haspopup": "menu";
  "aria-expanded": boolean;
  disabled: boolean;
  onClick: (e: ReactMouseEvent<HTMLElement>) => void;
};

export const MENU_PANEL = "pop-menu origin-top absolute z-40 mt-1 rounded-md border border-border bg-bg py-1 shadow-lg";
export const MENU_ITEM = "block w-full px-3 py-1.5 text-left text-xs";

export function useOutsideClose<T extends HTMLElement = HTMLDivElement>(
  extra?: RefObject<HTMLElement | null> | PopupDismissOptions,
) {
  const [open, setOpen] = useState(false);
  const ref = useRef<T>(null);
  const opts: PopupDismissOptions | undefined =
    extra && "current" in extra ? { extraRefs: [extra] } : extra;
  const optsRef = useRef(opts);
  useLayoutEffect(() => {
    optsRef.current = opts;
  });
  const close = useCallback(() => setOpen(false), []);
  const onEscape = useCallback(() => {
    const o = optsRef.current;
    if (o?.onEscape) {
      o.onEscape();
      return;
    }
    const roots = [ref.current, ...(o?.extraRefs?.map((r) => r?.current) ?? [])];
    const inside = isInsidePopup(roots, document.activeElement);
    setOpen(false);
    if (inside) {
      const trigger = ref.current?.matches("button,[aria-haspopup],[aria-expanded]")
        ? ref.current
        : ref.current?.querySelector<HTMLElement>("[aria-haspopup],[aria-expanded]");
      trigger?.focus();
    }
  }, []);
  usePopupDismiss(ref, open, close, { ...opts, onEscape });
  return { open, setOpen, ref };
}

export function menuKeys(e: ReactKeyboardEvent<HTMLElement>, close: () => void, root?: HTMLElement | null) {
  if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    close();
    return;
  }
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  const items = Array.from((root ?? e.currentTarget).querySelectorAll<HTMLElement>("[role^='menuitem']:not([disabled])"));
  if (!items.length) return;
  e.preventDefault();
  const at = items.indexOf(document.activeElement as HTMLElement);
  const by = e.key === "ArrowDown" ? 1 : -1;
  const next = at < 0 ? (by > 0 ? 0 : items.length - 1) : (at + by + items.length) % items.length;
  items[next].focus();
}

export function Menu({
  label, ariaLabel, items, disabled = false, link = false, align, trigger, menuLabel, panelClassName, itemClassName,
  position = "below",
}: {
  label?: ReactNode;
  ariaLabel?: string;
  items: MenuItem[];
  disabled?: boolean;
  link?: boolean;
  align?: "left" | "right";
  trigger?: (p: MenuTriggerProps) => ReactNode;
  menuLabel?: string;
  panelClassName?: string;
  itemClassName?: string;
  position?: "below" | "flip" | "fixed";
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const hydrated = useHydrated();
  const { open, setOpen, ref } = useOutsideClose({ extraRefs: [panelRef] });
  if (open && disabled) setOpen(false);
  useExitGhost(open, panelRef);
  usePortalOwner(panelRef, ref, open && position === "fixed");
  const [up, setUp] = useState(false);
  const [at, setAt] = useState<{ top: number; right: number; above: number; flipped: boolean } | null>(null);

  useEffect(() => {
    if (!open || position !== "fixed") return;
    const shut = (ev: Event) => {
      if (ev.target instanceof Node && panelRef.current?.contains(ev.target)) return;
      setOpen(false);
    };
    const shutResize = () => setOpen(false);
    window.addEventListener("scroll", shut, true);
    window.addEventListener("resize", shutResize);
    return () => {
      window.removeEventListener("scroll", shut, true);
      window.removeEventListener("resize", shutResize);
    };
  }, [open, position, setOpen]);

  useLayoutEffect(() => {
    if (!open || position !== "fixed" || !at || !panelRef.current) return;
    const h = panelRef.current.getBoundingClientRect().height;
    if (!at.flipped && at.top + h > window.innerHeight && at.above - h >= 8) setAt({ ...at, top: at.above - h, flipped: true });
  }, [open, position, at]);

  useLayoutEffect(() => {
    if (!open || position !== "flip" || !panelRef.current) return;
    const floor = Math.min(window.innerHeight, ref.current?.closest("main")?.getBoundingClientRect().bottom ?? Infinity);
    if (panelRef.current.getBoundingClientRect().bottom > floor) setUp(true);
  }, [open, position, ref]);

  const toggle = (e: ReactMouseEvent<HTMLElement>) => {
    if (!open) {
      setUp(false);
      const r = e.currentTarget.getBoundingClientRect();
      if (position === "fixed") setAt({ top: r.bottom + 4, right: Math.max(8, window.innerWidth - r.right), above: r.top - 4, flipped: false });
    }
    setOpen((o) => !o);
  };
  const close = () => {
    setOpen(false);
    ref.current?.querySelector<HTMLElement>("[aria-haspopup]")?.focus();
  };
  const right = (align ?? (link ? "right" : "left")) === "right";
  const panel = open && (position !== "fixed" || at) ? (
    <div ref={panelRef} role="menu" aria-label={menuLabel}
      style={position === "fixed" && at ? { top: at.top, right: at.right } : undefined}
      className={cn(MENU_PANEL, link ? "w-32" : "w-40",
        right ? "right-0 origin-top-right" : "left-0 origin-top-left",
        up && cn("bottom-full mb-1 mt-0", right ? "origin-bottom-right" : "origin-bottom-left"),
        position === "fixed" && cn("fixed mt-0", POPUP_Z),
        panelClassName)}>
      {items.map((item) => (
        <button
          key={item.key ?? String(item.label)}
          type="button"
          role="menuitem"
          disabled={item.disabled && !item.grey}
          aria-disabled={item.grey ? "true" : undefined}
          data-oi-reason={item.grey?.code}
          title={item.title}
          onClick={() => {
            close();
            if (item.grey) item.grey.onTap();
            else item.onClick?.();
          }}
          className={cn(
            MENU_ITEM,
            !item.disabled && !item.grey && "hover:bg-bg-elev-1",
            itemClassName,
            item.danger && "text-err",
            (item.disabled || item.grey) && "text-fg-dim cursor-not-allowed",
            item.grey && "opacity-50",
          )}
        >
          {item.label}
        </button>
      ))}
    </div>
  ) : null;
  return (
    <div ref={ref} className="relative inline-block text-left" onKeyDown={(e) => open && menuKeys(e, close, panelRef.current)}>
      {trigger ? trigger({ "aria-haspopup": "menu", "aria-expanded": open, disabled, onClick: toggle }) : link ? (
        <button type="button" aria-label={ariaLabel} aria-haspopup="menu" aria-expanded={open} disabled={disabled}
          onClick={toggle} className="text-[11px] text-fg-dim hover:text-fg underline underline-offset-2">
          {label}
        </button>
      ) : (
        <Button size="sm" variant="ghost" type="button" aria-label={ariaLabel} aria-haspopup="menu" aria-expanded={open}
          disabled={disabled}
          onClick={toggle}>
          {label}
        </Button>
      )}
      {panel && (position === "fixed" && hydrated ? createPortal(panel, document.body) : panel)}
    </div>
  );
}
