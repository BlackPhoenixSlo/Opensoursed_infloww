"use client";

import {
  forwardRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type MouseEvent as ReactMouseEvent,
  type ReactNode, type SelectHTMLAttributes,
} from "react";
import { Loader2, Search, X, type LucideIcon } from "lucide-react";

import { cn } from "@/lib/utils";

export type IfOption<T extends string = string> = {
  value: T; label: ReactNode; text?: string; disabled?: boolean; title?: string; ariaLabel?: string; separatorBefore?: boolean;
};

export type IconProp = { icon?: LucideIcon };

export const HB_TEXT = "text-white [html[data-theme=light]_&]:text-fg";
export const HB_DIM = "text-[#a3a3a3] [html[data-theme=light]_&]:text-fg-dim";
export const HB_FILL_1 = "bg-[#1a1a1a] [html[data-theme=light]_&]:bg-black/5";
export const HB_FILL_2 = "bg-[#232323] [html[data-theme=light]_&]:bg-black/5";
export const HB_FILL_3 = "bg-[#2c2c2c] [html[data-theme=light]_&]:bg-black/[.09]";
export const HB_HAIR = "border-white/[.09] [html[data-theme=light]_&]:border-black/[.09]";
export const IF_FIELD = "rounded-md border border-border bg-bg text-[14px] text-fg hover:border-accent";

type IfButtonVariant = "primary" | "default" | "link";

export function ifButtonClass(variant: IfButtonVariant = "default", size: "md" | "lg" = "md", className?: string) {
  return cn(
    "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-md text-[14px] transition-colors",
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40",
    "disabled:cursor-not-allowed disabled:opacity-50 aria-pressed:disabled:cursor-default aria-pressed:disabled:opacity-100",
    size === "lg" ? "h-9" : "h-8",
    variant === "primary" && "bg-accent px-[15px] text-white hover:bg-accent-hover",
    variant === "default" && "border border-border bg-transparent px-[15px] text-fg hover:border-accent hover:text-accent",
    variant === "link" && "px-0 text-accent hover:text-accent-hover",
    className,
  );
}

export const IfButton = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & IconProp & { variant?: IfButtonVariant; size?: "md" | "lg" }
>(({ variant = "default", size = "md", icon: Icon, className, children, type = "button", ...rest }, ref) => (
  <button
    ref={ref}
    type={type}
    className={ifButtonClass(variant, size, className)}
    {...rest}
  >
    {Icon && <Icon className="h-3.5 w-3.5" aria-hidden />}
    {children}
  </button>
));
IfButton.displayName = "IfButton";

export const IfInput = forwardRef<
  HTMLInputElement,
  Omit<InputHTMLAttributes<HTMLInputElement>, "size"> & { size?: "md" | "lg" | "xl"; search?: boolean; onClear?: () => void }
>(({ size = "md", search, onClear, className, ...rest }, ref) => {
  const showClear = Boolean(search && onClear && !rest.disabled && !rest.readOnly && rest.value !== undefined && String(rest.value).length > 0);
  const height = size === "xl" ? "h-10" : size === "lg" ? "h-9" : "h-8";
  return (
    <span className={cn(IF_FIELD, "relative inline-flex items-center focus-within:border-accent", height, className)}>
      <input
        ref={ref}
        className={cn("h-full w-full min-w-0 bg-transparent px-[11px] outline-none placeholder:text-muted", search && "pr-8")}
        {...rest}
      />
      {showClear ? (
        <button
          type="button"
          onClick={onClear}
          aria-label="Clear search"
          className="absolute right-[9px] grid h-5 w-5 place-items-center rounded text-muted hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
        >
          <X aria-hidden className="h-3.5 w-3.5" />
        </button>
      ) : search && (
        <Search aria-hidden className="pointer-events-none absolute right-[11px] h-3.5 w-3.5 text-muted" />
      )}
    </span>
  );
});
IfInput.displayName = "IfInput";

export const IfNativeSelect = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, ...rest }, ref) => (
    <select ref={ref}
      className={cn(IF_FIELD, "h-8 px-[11px] outline-none focus:border-accent disabled:cursor-not-allowed disabled:opacity-50", className)}
      {...rest} />
  ),
);
IfNativeSelect.displayName = "IfNativeSelect";

export type SegmentMeta = {
  "aria-disabled"?: boolean | "true" | "false";
  "aria-describedby"?: string;
  title?: string;
  onClick?: (e: ReactMouseEvent<HTMLButtonElement>) => void;
  [data: `data-${string}`]: string | undefined;
};

function segmentMeta(m: SegmentMeta | undefined) {
  if (!m) return {};
  const data = Object.fromEntries(Object.entries(m).filter(([k, v]) => k.startsWith("data-") && typeof v === "string"));
  return { ...data, "aria-disabled": m["aria-disabled"], "aria-describedby": m["aria-describedby"], title: m.title };
}

export function IfSegmented<T extends string>({ options, value, onChange, "aria-label": ariaLabel, className, compact = false, optionProps }: {
  options: IfOption<T>[];
  value: T;
  onChange: (value: T) => void;
  "aria-label"?: string;
  className?: string;
  compact?: boolean;
  optionProps?: SegmentMeta;
}) {
  const meta = segmentMeta(optionProps);
  return (
    <div role="radiogroup" aria-label={ariaLabel}
      className={cn("inline-flex rounded-[4px] border border-border bg-bg-elev-1 p-1", className)}>
      {options.map((o) => (
        <button key={o.value} {...meta} type="button" role="radio" aria-checked={o.value === value} aria-label={o.ariaLabel} disabled={o.disabled}
          onClick={(e) => {
            optionProps?.onClick?.(e);
            if (!e.defaultPrevented) onChange(o.value);
          }}
          className={cn(
            "h-6 whitespace-nowrap rounded-[4px] text-[12px] transition-colors disabled:opacity-50",
            compact ? "px-2" : "px-5",
            o.value === value ? "bg-bg-elev-2 text-accent" : "text-fg-dim hover:text-fg",
          )}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export type IfSwitchGrey = {
  "aria-disabled": "true";
  title: string;
  "data-oi-reason": string;
  onClick: (e: ReactMouseEvent) => void;
};

export function IfSwitch({ id, checked, onChange, label, loading, disabled, grey, "aria-label": ariaLabel, className, title }: {
  id?: string;
  title?: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  label?: ReactNode;
  loading?: boolean;
  disabled?: boolean;
  grey?: IfSwitchGrey | null;
  "aria-label"?: string;
  className?: string;
}) {
  const off = disabled || loading || !!grey;
  return (
    <button id={id} type="button" role="switch" aria-checked={checked} aria-label={ariaLabel} aria-busy={loading || undefined} title={title}
      disabled={off && !grey} onClick={() => onChange(!checked)} {...grey}
      className={cn("inline-flex items-center gap-4 text-left disabled:cursor-not-allowed", grey && "cursor-not-allowed", className)}>
      <span aria-hidden className={cn(
        "relative h-[22px] w-11 shrink-0 rounded-full transition-colors",
        checked ? "bg-[#2d74ff]" : "bg-white/25 [html[data-theme=light]_&]:bg-black/25",
        off && "opacity-[.65]",
      )}>
        <span className={cn(
          "absolute top-[2px] grid h-[18px] w-[18px] place-items-center rounded-full bg-white transition-[left]",
          checked ? "left-6" : "left-[2px]",
        )}>
          {loading && <Loader2 className="h-3.5 w-3.5 animate-spin text-[#2d74ff]" />}
        </span>
      </span>
      {label && <span className="text-[14px] text-fg">{label}</span>}
    </button>
  );
}
