"use client";

import { useCallback, useRef, useState } from "react";
import { Smile } from "lucide-react";

import { usePopupDismiss } from "@/hooks/usePopupDismiss";
import { preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { cn } from "@/lib/utils";
import { emojiPopoverMod } from "./chatChunks";

export function insertAtCursor(
  input: HTMLInputElement | HTMLTextAreaElement,
  current: string,
  inserted: string,
  setValue: (s: string) => void,
) {
  const start = input.selectionStart ?? current.length;
  const end = input.selectionEnd ?? start;
  const next = current.slice(0, start) + inserted + current.slice(end);
  setValue(next);
  const caret = start + inserted.length;
  setTimeout(() => {
    input.focus();
    input.setSelectionRange(caret, caret);
  }, 0);
}

export function EmojiPickerButton({
  onInsert, disabled, align = "right", triggerClassName, messagesPro,
}: {
  onInsert: (e: string) => void;
  disabled?: boolean;
  align?: "left" | "right";
  triggerClassName?: string;
  messagesPro?: boolean;
}) {
  const [open, setOpen] = useState(false);
  if (open && disabled) setOpen(false);
  const lastTabRef = useRef<string | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const mod = useLazyModule(emojiPopoverMod, open);
  const close = useCallback(() => setOpen(false), []);
  const rememberTab = useCallback((t: string) => { lastTabRef.current = t; }, []);
  usePopupDismiss(containerRef, open, close, { extraRefs: [panelRef] });

  return (
    <div ref={containerRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        data-track="emoji"
        disabled={disabled}
        onPointerEnter={() => preloadQuietly(emojiPopoverMod)}
        onFocus={() => preloadQuietly(emojiPopoverMod)}
        onClick={() => setOpen((v) => !v)}
        className={cn(
          "w-8 h-8 grid place-items-center rounded-md hover:bg-bg-elev-1 disabled:opacity-40",
          messagesPro && (open ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg"),
          triggerClassName,
        )}
        aria-label="Emoji picker"
        title="Emoji picker"
      >
        {messagesPro ? <Smile size={20} strokeWidth={1.6} aria-hidden /> : "😊"}
      </button>
      {open && mod && (
        <mod.EmojiPickerPopover
          anchorRef={buttonRef}
          containerRef={containerRef}
          panelRef={panelRef}
          align={align}
          messagesPro={messagesPro}
          savedTab={lastTabRef.current}
          onTabChange={rememberTab}
          onInsert={onInsert}
          onClose={close}
        />
      )}
    </div>
  );
}
