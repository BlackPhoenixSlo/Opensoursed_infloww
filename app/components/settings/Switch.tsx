"use client";

import { cn } from "@/lib/utils";

export function Switch({
  checked,
  label,
  title,
  onChange,
}: {
  checked: boolean;
  label: string;
  title?: string;
  onChange?: (next: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={!onChange}
      title={title}
      onClick={onChange && (() => onChange(!checked))}
      className={cn(
        "relative shrink-0 w-11 h-[22px] rounded-full transition-colors disabled:opacity-[.65] disabled:cursor-not-allowed",
        checked ? "bg-[var(--if-switch-on)]" : "bg-[var(--if-switch-off)]",
      )}
    >
      <span
        aria-hidden
        className={cn(
          "absolute top-0.5 left-0.5 w-[18px] h-[18px] rounded-full bg-white transition-transform",
          checked && "translate-x-[22px]",
        )}
      />
    </button>
  );
}
