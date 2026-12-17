"use client";

import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from "lucide-react";

import { dayAllowed, dayKey, monthGrid, pad } from "@/components/ui/ifDateValue";
import { cn } from "@/lib/utils";

const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
const CELL = "h-7 rounded text-[13px] tabular-nums";
const NAV = "grid h-7 w-7 place-items-center rounded text-muted hover:bg-bg-elev-2 hover:text-fg";

export const monthLabel = (month: string) =>
  new Date(Number(month.slice(0, 4)), Number(month.slice(5, 7)) - 1, 1).toLocaleString("en-US", { month: "short", year: "numeric" });

export function IfCalendar({
  month, selected, min, max, years = false, tabIndex, onMonth, onPick,
}: {
  month: string;
  selected: string;
  min?: string;
  max?: string;
  years?: boolean;
  tabIndex?: number;
  onMonth: (by: number) => void;
  onPick: (day: string) => void;
}) {
  const today = dayKey(new Date());
  const nav = (label: string, by: number, Icon: typeof ChevronLeft) => (
    <button type="button" tabIndex={tabIndex} aria-label={label} onClick={() => onMonth(by)} className={NAV}>
      <Icon aria-hidden className="h-4 w-4" />
    </button>
  );
  return (
    <div>
      <div className="flex h-10 items-center justify-between border-b border-border px-2">
        <div className="flex gap-1">{years && nav("Previous year", -12, ChevronsLeft)}{nav("Previous month", -1, ChevronLeft)}</div>
        <span className="font-medium">{month && monthLabel(month)}</span>
        <div className="flex gap-1">{nav("Next month", 1, ChevronRight)}{years && nav("Next year", 12, ChevronsRight)}</div>
      </div>
      <div className="grid grid-cols-7 gap-y-1 p-2">
        {WEEKDAYS.map((w) => <span key={w} className="grid h-7 place-items-center text-[12px] text-muted">{w}</span>)}
        {month && monthGrid(month).map((d) => {
          const ok = dayAllowed(d, min, max);
          return (
            <button key={d} type="button" tabIndex={tabIndex} aria-label={d} title={d} aria-pressed={d === selected}
              aria-current={d === today ? "date" : undefined} disabled={!ok} onClick={() => onPick(d)}
              className={cn(CELL, "mx-auto w-7",
                d.slice(0, 7) !== month && "text-muted",
                d === selected ? "bg-accent text-white" : "hover:bg-bg-elev-2",
                d === today && d !== selected && "ring-1 ring-inset ring-accent",
                !ok && "cursor-not-allowed opacity-30 hover:bg-transparent")}>
              {Number(d.slice(8))}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function IfTimeColumn({
  label, items, selected, text = pad, tabIndex, className, onPick,
}: {
  label: string;
  items: number[];
  selected?: number;
  text?: (n: number) => string;
  tabIndex?: number;
  className?: string;
  onPick: (n: number) => void;
}) {
  return (
    <div data-col aria-label={label} className={cn("relative h-[232px] w-14 overflow-y-auto py-1 [scrollbar-width:thin]", className)}>
      {items.map((n) => (
        <button key={n} type="button" tabIndex={tabIndex} aria-label={`${label} ${text(n)}`} aria-pressed={n === selected}
          onClick={() => onPick(n)}
          className={cn(CELL, "block w-full", n === selected ? "bg-selected font-medium text-fg" : "hover:bg-bg-elev-2")}>
          {text(n)}
        </button>
      ))}
    </div>
  );
}
