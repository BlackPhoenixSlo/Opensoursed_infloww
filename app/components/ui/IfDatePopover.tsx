"use client";

import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { IfCalendar, IfTimeColumn } from "@/components/ui/IfCalendar";
import {
  clampValue, dayAllowed, dayKey, joinValue, minuteOptions, setTimePart, shiftMonth, splitValue, timeKey,
  type DateMode,
} from "@/components/ui/ifDateValue";
import { POPUP_Z, useHydrated, usePopupDismiss, usePortalOwner } from "@/hooks/usePopupDismiss";
import { cn } from "@/lib/utils";

function emit(el: HTMLInputElement, value: string) {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

const HOURS = Array.from({ length: 24 }, (_, i) => i);

export function IfDatePopover({
  type, inputRef, value, min, max, step, onClose,
}: {
  type: DateMode;
  inputRef: RefObject<HTMLInputElement | null>;
  value: string;
  min?: string;
  max?: string;
  step?: string | number;
  onClose: () => void;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const hydrated = useHydrated();
  const today = dayKey(new Date());
  const { day, time } = splitValue(type, value);
  const [month, setMonth] = useState(() => (splitValue(type, inputRef.current?.value ?? value).day || today).slice(0, 7));
  const [, rerender] = useState(0);

  const pick = (v: string, close: boolean) => {
    if (inputRef.current) emit(inputRef.current, clampValue(v, min, max));
    rerender((n) => n + 1);
    if (close) onClose();
  };

  usePortalOwner(panel, inputRef, true);
  usePopupDismiss(inputRef, true, onClose, { extraRefs: [panel] });

  useLayoutEffect(() => {
    const el = inputRef.current, box = panel.current;
    if (!el || !box) return;
    const r = el.getBoundingClientRect();
    const below = r.bottom + 4;
    const top = below + box.offsetHeight > window.innerHeight - 8 && r.top - 4 - box.offsetHeight >= 8
      ? r.top - 4 - box.offsetHeight : below;
    const left = Math.max(8, Math.min(r.left, window.innerWidth - box.offsetWidth - 8));
    box.style.top = `${top}px`;
    box.style.left = `${left}px`;
    box.style.visibility = "visible";
    box.querySelectorAll<HTMLElement>("[data-col]").forEach((col) => {
      const sel = col.querySelector<HTMLElement>("[aria-pressed=true]");
      if (sel) col.scrollTop = sel.offsetTop - 4;
    });
  }, [inputRef]);

  useEffect(() => {
    const inside = (t: EventTarget | null) => t instanceof Node && (!!panel.current?.contains(t) || !!inputRef.current?.contains(t));
    const scroll = (e: Event) => { if (!inside(e.target)) onClose(); };
    window.addEventListener("scroll", scroll, true);
    window.addEventListener("resize", onClose);
    return () => {
      window.removeEventListener("scroll", scroll, true);
      window.removeEventListener("resize", onClose);
    };
  }, [inputRef, onClose]);

  const nowValue = joinValue(type, today, timeKey(new Date()));
  const btn = (key: string, label: string, onPick: () => void, cls: string, extra: Record<string, unknown> = {}) => (
    <button key={key} type="button" tabIndex={-1} onClick={onPick} className={cls} {...extra}>{label}</button>
  );

  const calendar = (
    <div className="w-[248px]">
      <IfCalendar month={month} selected={day} min={min} max={max} tabIndex={-1}
        onMonth={(by) => setMonth((m) => shiftMonth(m, by))}
        onPick={(d) => {
          if (d.slice(0, 7) !== month) setMonth(d.slice(0, 7));
          pick(joinValue(type, d, time), type === "date");
        }} />
    </div>
  );

  const column = (label: string, items: number[], part: "h" | "m") => (
    <IfTimeColumn label={label} items={items} tabIndex={-1}
      selected={time ? Number(time.slice(part === "h" ? 0 : 3, part === "h" ? 2 : 5)) : undefined}
      onPick={(n) => pick(joinValue(type, day || today, setTimePart(time, part, n)), false)} />
  );

  const clock = (
    <div className={cn(type === "datetime-local" && "border-l border-border")}>
      <div className="flex h-10 items-center justify-center border-b border-border tabular-nums text-fg-dim">{time || "--:--"}</div>
      <div className="flex divide-x divide-border">
        {column("Hour", HOURS, "h")}
        {column("Minute", minuteOptions(step), "m")}
      </div>
    </div>
  );

  const content = (
    <div
      ref={panel}
      role="dialog"
      aria-label={type === "time" ? "Choose time" : "Choose date"}
      style={{ left: 0, top: 0, visibility: "hidden" }}
      onMouseDown={(e) => e.preventDefault()}
      className={cn("pop-menu fixed origin-top-left overflow-hidden rounded-md border border-border bg-panel text-[14px] text-fg shadow-lg", POPUP_Z)}
    >
      <div className="flex">
        {type !== "time" && calendar}
        {type !== "date" && clock}
      </div>
      <div className="flex h-10 items-center justify-between gap-4 border-t border-border px-3">
        {btn("now", type === "date" ? "Today" : "Now", () => pick(nowValue, type === "date"),
          "text-accent hover:text-accent-hover disabled:cursor-not-allowed disabled:opacity-40",
          { disabled: type !== "time" && !dayAllowed(today, min, max) })}
        {type !== "date" && btn("ok", "OK", onClose,
          "h-6 rounded bg-accent px-2.5 text-[12px] text-white hover:bg-accent-hover")}
      </div>
    </div>
  );
  return hydrated ? createPortal(content, document.body) : content;
}
