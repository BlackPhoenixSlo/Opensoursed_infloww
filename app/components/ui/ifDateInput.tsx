"use client";

import { forwardRef, useCallback, useRef, useState, type InputHTMLAttributes } from "react";

import { IF_FIELD } from "@/components/ui/ifControls";
import type { DateMode } from "@/components/ui/ifDateValue";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { cn } from "@/lib/utils";

export const ifDatePopoverMod = lazyModule(() => import("./IfDatePopover"));

const preloadPopover = () => {
  if (typeof window !== "undefined" && window.matchMedia?.("(pointer: coarse)")?.matches) return;
  preloadQuietly(ifDatePopoverMod);
};

export const IF_DATE_FIELD = cn(IF_FIELD, "h-8 px-[11px] outline-none focus:border-accent disabled:cursor-not-allowed disabled:opacity-50");

export const IfDateInput = forwardRef<HTMLInputElement, Omit<InputHTMLAttributes<HTMLInputElement>, "type"> & {
  type: DateMode;
  bare?: boolean;
}>(({ type, bare, className, onClick, onKeyDown, onBlur, onFocus, onPointerEnter, onPointerDown, ...rest }, ref) => {
  const input = useRef<HTMLInputElement | null>(null);
  const setRef = useCallback((el: HTMLInputElement | null) => {
    input.current = el;
    if (typeof ref === "function") ref(el);
    else if (ref) ref.current = el;
  }, [ref]);
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const mod = useLazyModule(ifDatePopoverMod, open);

  const openPanel = () => {
    if (open || rest.disabled || rest.readOnly) return;
    if (window.matchMedia?.("(pointer: coarse)")?.matches) return;
    setOpen(true);
  };

  const value = rest.value != null ? String(rest.value) : input.current?.value ?? "";

  return (
    <>
      <input
        ref={setRef}
        type={type}
        {...rest}
        className={cn("if-date", className, !bare && "if-date-icon pr-7")}
        onPointerEnter={(e) => { onPointerEnter?.(e); if (!rest.disabled && !rest.readOnly) preloadPopover(); }}
        onPointerDown={(e) => { onPointerDown?.(e); if (!rest.disabled && !rest.readOnly) preloadPopover(); }}
        onFocus={(e) => { onFocus?.(e); if (!rest.disabled && !rest.readOnly) preloadPopover(); }}
        onClick={(e) => { onClick?.(e); openPanel(); }}
        onKeyDown={(e) => {
          onKeyDown?.(e);
          if (e.key === "Escape" && open) { e.preventDefault(); e.stopPropagation(); setOpen(false); }
          else if (e.key === "Enter" && open) setOpen(false);
        }}
        onBlur={(e) => { onBlur?.(e); setOpen(false); }}
      />
      {open && mod && (
        <mod.IfDatePopover
          type={type}
          inputRef={input}
          value={value}
          min={rest.min as string | undefined}
          max={rest.max as string | undefined}
          step={rest.step}
          onClose={close}
        />
      )}
    </>
  );
});
IfDateInput.displayName = "IfDateInput";
