"use client";


import {
  Fragment, useEffect, useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode,
} from "react";
import { ChevronDown } from "lucide-react";

import { useOutsideClose } from "@/components/ui/Menu";
import {
  HB_DIM, HB_FILL_1, HB_FILL_2, HB_FILL_3, HB_HAIR, HB_TEXT, IF_FIELD, IfNativeSelect,
  type IconProp, type IfOption,
} from "@/components/ui/ifControls";
import { cn } from "@/lib/utils";

export { HB_DIM, HB_FILL_1, HB_FILL_2, HB_FILL_3, HB_HAIR, HB_TEXT, IF_FIELD, IfNativeSelect, type IconProp, type IfOption };


const optionText = (o: IfOption) => o.text ?? (typeof o.label === "string" ? o.label : o.value);

export function Listbox<T extends string>({
  value, options, onChange, renderValue, placeholder, searchable, searchPlaceholder, disabled, id, ariaLabel, ariaDescribedby,
  className, triggerClassName, menuClassName, chevronClassName, openUp,
}: {
  value: T | null | undefined;
  options: IfOption<T>[];
  onChange: (value: T) => void;
  renderValue?: (option: IfOption<T> | undefined) => ReactNode;
  placeholder?: string;
  searchable?: boolean;
  searchPlaceholder?: string;
  disabled?: boolean;
  id?: string;
  ariaLabel?: string;
  ariaDescribedby?: string;
  className?: string;
  triggerClassName: string;
  menuClassName: string;
  chevronClassName?: string;
  openUp?: boolean;
}) {
  const { open, setOpen, ref } = useOutsideClose();
  const [active, setActive] = useState(0);
  const [query, setQuery] = useState("");
  const listId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const selected = options.find((o) => o.value === value);
  const q = query.trim().toLowerCase();
  const shown = searchable && q ? options.filter((o) => optionText(o).toLowerCase().includes(q)) : options;
  useEffect(() => {
    if (open) document.getElementById(`${listId}-${active}`)?.scrollIntoView?.({ block: "nearest" });
  }, [open, active, listId]);

  const openMenu = () => {
    if (disabled) return;
    setQuery("");
    setActive(Math.max(0, options.findIndex((o) => o.value === value)));
    setOpen(true);
  };
  const close = (refocus = true) => {
    setOpen(false);
    if (refocus) triggerRef.current?.focus();
  };
  const pick = (o: IfOption<T> | undefined) => {
    if (!o || o.disabled) return;
    onChange(o.value);
    close();
  };
  const move = (by: number) => {
    if (!shown.length) return;
    setActive((i) => (Math.min(i, shown.length - 1) + by + shown.length) % shown.length);
  };

  const onKey = (e: ReactKeyboardEvent) => {
    if (!open) {
      if (["Enter", " ", "ArrowDown", "ArrowUp"].includes(e.key)) { e.preventDefault(); openMenu(); }
      return;
    }
    if (e.key === "ArrowDown") { e.preventDefault(); move(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
    else if (e.key === "Enter" || (e.key === " " && !searchable)) { e.preventDefault(); pick(shown[active]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === "Tab") close(false);
  };

  const optionId = (i: number) => `${listId}-${i}`;
  return (
    <div ref={ref} className={cn("relative inline-block", className)}>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open && !searchable && shown[active] ? optionId(active) : undefined}
        aria-label={ariaLabel}
        aria-describedby={ariaDescribedby}
        disabled={disabled}
        onClick={() => (open ? close(false) : openMenu())}
        onKeyDown={onKey}
        className={cn("flex w-full items-center gap-2 text-left disabled:cursor-not-allowed disabled:opacity-50", triggerClassName)}
      >
        <span className={cn("min-w-0 flex-1 truncate", !selected && "text-muted")}>
          {renderValue ? renderValue(selected) : selected?.label ?? placeholder}
        </span>
        <ChevronDown aria-hidden className={cn("h-3 w-3 shrink-0 text-muted transition-transform", open && "rotate-180", chevronClassName)} />
      </button>
      {open && (
        <div className={cn("absolute left-0 z-50 min-w-full overflow-hidden rounded-md py-1 shadow-lg",
          openUp ? "bottom-full mb-1" : "top-full mt-1", menuClassName)}>
          {searchable && (
            <div className="px-2 pb-1">
              <input
                autoFocus
                aria-label="Search"
                aria-controls={listId}
                aria-activedescendant={shown[active] ? optionId(active) : undefined}
                value={query}
                onChange={(e) => { setQuery(e.target.value); setActive(0); }}
                onKeyDown={onKey}
                className="h-7 w-full rounded border border-border bg-transparent px-2 text-[14px] text-fg outline-none placeholder:text-muted focus:border-accent"
                placeholder={searchPlaceholder ?? "Search"}
              />
            </div>
          )}
          <ul role="listbox" id={listId} aria-label={ariaLabel} className="max-h-64 overflow-y-auto">
            {shown.map((o, i) => (
              <Fragment key={o.value}>
                {o.separatorBefore && i > 0 && (
                  <li role="separator" aria-hidden="true" className="my-1 border-t border-border" />
                )}
                <li
                  id={optionId(i)}
                  role="option"
                  aria-selected={o.value === value}
                  aria-disabled={o.disabled || undefined}
                  title={o.title}
                  onMouseEnter={() => setActive(i)}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => pick(o)}
                  className={cn(
                    "flex min-h-8 cursor-pointer items-center gap-2 whitespace-nowrap px-3 py-1 text-[14px] text-fg",
                    i === active && "bg-bg-elev-2",
                    o.value === value && "font-medium text-accent",
                    o.disabled && "cursor-not-allowed opacity-50",
                  )}
                >
                  {o.label}
                </li>
              </Fragment>
            ))}
            {!shown.length && <li className="px-3 py-2 text-[14px] text-muted">No data</li>}
          </ul>
        </div>
      )}
    </div>
  );
}

type SelectProps<T extends string> = {
  value: T | null | undefined;
  options: IfOption<T>[];
  onChange: (value: T) => void;
  placeholder?: string;
  searchable?: boolean;
  searchPlaceholder?: string;
  disabled?: boolean;
  id?: string;
  "aria-label"?: string;
  "aria-describedby"?: string;
  className?: string;
};

export function IfSelect<T extends string>({ size = "md", ...p }: SelectProps<T> & { size?: "md" | "lg" | "field" }) {
  return (
    <Listbox
      {...p}
      ariaLabel={p["aria-label"]}
      ariaDescribedby={p["aria-describedby"]}
      triggerClassName={cn(IF_FIELD, "px-[11px]", size === "lg" ? "h-9 text-fg-dim" : size === "field" ? "h-9 rounded-lg" : "h-8")}
      menuClassName="border border-border bg-panel"
    />
  );
}

export const HbFilter =
  "h-7 rounded-[4px] border-0 bg-[#161616] px-3 text-[14px] text-fg placeholder:text-[#a6a6a6] outline-none " +
  "focus-visible:ring-1 focus-visible:ring-border-light " +
  "[html[data-theme=light]_&]:bg-white [html[data-theme=light]_&]:shadow-[inset_0_0_0_1px_var(--color-border-light)] " +
  "[html[data-theme=light]_&]:placeholder:text-fg-dim";

export const HbFilterLg = cn(HbFilter, "h-9 rounded-lg text-[16px]");

export function HbSelect<T extends string>({ size = "md", icon: Icon, ...p }: SelectProps<T> & IconProp & { size?: "md" | "lg" }) {
  return (
    <Listbox
      {...p}
      ariaLabel={p["aria-label"]}
      ariaDescribedby={p["aria-describedby"]}
      triggerClassName={size === "lg" ? HbFilterLg : HbFilter}
      chevronClassName="h-4 w-4 text-[#a6a6a6]"
      menuClassName={cn("border bg-panel", HB_HAIR)}
      renderValue={Icon ? (o) => (
        <span className="flex min-w-0 items-center gap-2">
          <Icon className="h-4 w-4 shrink-0 text-fg" aria-hidden />
          <span className={cn("truncate", !o && "text-[#a6a6a6]")}>{o?.label ?? p.placeholder}</span>
        </span>
      ) : undefined}
    />
  );
}
