"use client";

import { preloadQuietly } from "@/lib/lazyModule";
import { cn } from "@/lib/utils";
import { gifPickerStripMod } from "./chatSurfaceChunks";
import { TOOLBAR_ICON } from "./ComposerToolbar";
import { NotWiredNote, useGreyTap } from "./NotWired";

export function GifPickerButton({
  open, onToggle, disabled, messagesPro, offReason,
}: {
  open: boolean;
  onToggle: () => void;
  disabled?: boolean;
  messagesPro?: boolean;
  offReason?: string;
}) {
  const offTap = useGreyTap(offReason);
  if (messagesPro) {
    return (
      <span className="relative inline-flex">
        <button
          type="button"
          data-gif-trigger
          disabled={disabled && !offReason}
          aria-label="GIF"
          onPointerEnter={() => !offReason && preloadQuietly(gifPickerStripMod)}
          onFocus={() => !offReason && preloadQuietly(gifPickerStripMod)}
          {...(offTap.props ?? { onClick: onToggle, title: "Send a GIF" })}
          className={cn(
            TOOLBAR_ICON,
            offReason && "opacity-40 cursor-not-allowed",
            open ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg",
          )}
        >
          <svg width={20} height={20} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.4} aria-hidden>
            <rect x="3" y="6" width="18" height="12" rx="2" />
            <text x="12" y="15" fontSize="7" fontWeight="700" textAnchor="middle" fill="currentColor" stroke="none">GIF</text>
          </svg>
        </button>
        <NotWiredNote open={offTap.open} className="bottom-full left-1/2 -translate-x-1/2 mb-1">{offReason}</NotWiredNote>
      </span>
    );
  }
  return (
    <button
      type="button"
      data-gif-trigger
      disabled={disabled}
      onClick={onToggle}
      className={cn(
        "w-8 h-8 grid place-items-center rounded-md border text-sm",
        open
          ? "bg-accent/15 text-[var(--inf-accent-text,var(--color-accent))] border-accent/40"
          : "bg-transparent text-fg-dim border-border hover:bg-bg-elev-1",
        disabled && "opacity-40 cursor-not-allowed",
      )}
      aria-label="GIF picker"
      title="Send a GIF"
    >
      🎬
    </button>
  );
}
