"use client";

import { cn } from "@/lib/utils";

export function InboxSegments({
  label, value, groups, withAll = false, disabled = false, disabledTitle, className, onPick,
}: {
  label: string;
  value: number | null;
  groups: number;
  withAll?: boolean;
  disabled?: boolean;
  disabledTitle?: string;
  className?: string;
  onPick: (group: number | null) => void;
}) {
  const options = [...(withAll ? [null] : []), ...Array.from({ length: groups }, (_, i) => i + 1)];
  return (
    <div role="group" aria-label={label} className={cn("inline-flex max-w-full shrink-0 flex-wrap overflow-hidden rounded-md border border-border", className)}>
      {options.map((g) => (
        <button
          key={g ?? "all"}
          type="button"
          aria-pressed={value === g}
          disabled={disabled}
          title={disabled && disabledTitle ? disabledTitle : (g == null ? "All inboxes" : `Inbox ${g}`)}
          onClick={() => onPick(g)}
          className={cn(
            "h-9 min-w-9 px-2 text-xs border-l border-border first:border-l-0 md:h-7 md:min-w-7 disabled:cursor-not-allowed disabled:opacity-60",
            value === g ? "bg-accent text-white" : "text-fg hover:bg-bg-elev-1",
          )}
        >
          {g ?? "All"}
        </button>
      ))}
    </div>
  );
}
