"use client";

import { useLayoutEffect, type FormEvent, type ReactNode, type RefObject } from "react";

import { cn } from "@/lib/utils";

export function ReplyBar({
  name, value, onChange, onFocus, onSubmit, canSend, disabled, emoji, trailing, status, inputRef, autoFocus,
}: {
  name: string;
  value: string;
  onChange: (text: string) => void;
  onFocus?: () => void;
  onSubmit: (e: FormEvent) => void;
  canSend: boolean;
  disabled?: boolean;
  emoji?: ReactNode;
  trailing?: ReactNode;
  status?: ReactNode;
  inputRef?: RefObject<HTMLInputElement | null>;
  autoFocus?: boolean;
}) {
  useLayoutEffect(() => {
    const el = inputRef?.current;
    if (!autoFocus || !el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, [autoFocus, inputRef]);
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-1">
      <div className="flex items-center">
        <div className="min-w-0 flex-1 h-8 flex items-center rounded-md border border-[var(--inf-rule,var(--color-border))]">
          {emoji && <span className="shrink-0 pl-0.5">{emoji}</span>}
          <input
            ref={inputRef}
            type="text"
            aria-label={`Reply to ${name}`}
            placeholder="Quick reply"
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onFocus={onFocus}
            disabled={disabled}
            className={cn(
              "min-w-0 flex-1 h-full bg-transparent pr-2 text-[14px] text-fg placeholder:text-fg-dim outline-none",
              !emoji && "pl-2",
            )}
          />
        </div>
        <button
          type="submit"
          disabled={!canSend}
          className="ml-2.5 h-8 px-4 shrink-0 rounded-md bg-accent text-[14px] font-medium text-white disabled:bg-[var(--inf-send-idle,var(--color-bg-elev-2))] disabled:text-[var(--inf-send-idle-text,var(--color-fg-dim))]"
        >
          Reply
        </button>
        {trailing && <span className="ml-4 shrink-0 flex">{trailing}</span>}
      </div>
      {status}
    </form>
  );
}
