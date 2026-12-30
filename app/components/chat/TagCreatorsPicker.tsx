"use client";

import { memo, useCallback, useEffect, useRef, useState } from "react";
import { AtSign, Plus } from "lucide-react";

import { usePopupDismiss } from "@/hooks/usePopupDismiss";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import type { TaggedCreatorChoice } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { TOOLBAR_ICON } from "./ComposerToolbar";
import { NotWiredNote, useGreyTap } from "./NotWired";

const popoverMod = lazyModule(() => import("./TagCreatorsPopover"));

export type { TaggedCreatorChoice };

export interface TagCreatorsPickerProps {
  accountId: string | null;
  selected: TaggedCreatorChoice[];
  onChange: (next: TaggedCreatorChoice[]) => void;
  disabled?: boolean;
  messagesPro?: boolean;
  offReason?: string;
  addLabel?: string;
}

export const TagCreatorsPicker = memo(function TagCreatorsPicker({
  accountId, selected, onChange, disabled: busy, messagesPro, offReason, addLabel,
}: TagCreatorsPickerProps) {
  const disabled = busy || !!offReason;
  const offTap = useGreyTap(offReason);
  const [open, setOpen] = useState(false);
  if (open && (disabled || !accountId)) setOpen(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const pop = useLazyModule(popoverMod, open);
  const close = useCallback(() => setOpen(false), []);
  const preload = () => { if (!offReason) preloadQuietly(popoverMod); };
  usePopupDismiss(rootRef, open, close, { extraRefs: [panelRef] });

  useEffect(() => (offReason ? undefined : enqueueIdleChunks([popoverMod], 3)), [offReason]);

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        disabled={(busy || !accountId) && !offReason}
        aria-label={messagesPro ? "Tag other Creators" : undefined}
        onPointerEnter={preload}
        onFocus={preload}
        onPointerDown={preload}
        {...(offTap.props ?? { onClick: () => setOpen((v) => !v), title: messagesPro ? "Tag other Creators" : "Tag other creators in this message" })}
        className={messagesPro ? cn(
          TOOLBAR_ICON,
          offReason && "opacity-40 cursor-not-allowed",
          open || selected.length > 0 ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg",
        ) : addLabel ? cn(
          "inline-flex items-center gap-1 rounded-md px-2 text-[14px] min-h-11 md:min-h-8",
          "text-[var(--inf-accent-text,var(--color-accent))] hover:bg-accent/10",
          (disabled || !accountId) && "opacity-40 cursor-not-allowed",
        ) : cn(
          "w-8 h-8 grid place-items-center rounded-md border text-sm font-semibold",
          open || selected.length > 0
            ? "bg-accent/15 text-[var(--inf-accent-text,var(--color-accent))] border-accent/40"
            : "bg-transparent text-fg-dim border-border hover:bg-bg-elev-1",
          (disabled || !accountId) && "opacity-40 cursor-not-allowed",
        )}
      >
        {messagesPro ? <AtSign size={20} aria-hidden /> : addLabel ? <>
          <Plus className="h-4 w-4" aria-hidden />{addLabel}
        </> : <>
          @{selected.length > 0 && (
            <span className="ml-0.5 text-[10px] tabular-nums">{selected.length}</span>
          )}
        </>}
      </button>
      <NotWiredNote open={offTap.open} className="bottom-full left-1/2 -translate-x-1/2 mb-1">{offReason}</NotWiredNote>
      {open && pop && (
        <pop.TagCreatorsPopover
          accountId={accountId}
          selected={selected}
          onChange={onChange}
          messagesPro={messagesPro}
          rootRef={rootRef}
          buttonRef={buttonRef}
          panelRef={panelRef}
          onClose={close}
        />
      )}
    </div>
  );
});

export const TaggedCreatorChips = memo(function TaggedCreatorChips({
  selected, onChange,
}: { selected: TaggedCreatorChoice[]; onChange: (next: TaggedCreatorChoice[]) => void }) {
  if (selected.length === 0) return null;
  return (
    <div className="flex items-center gap-1.5 flex-wrap bg-bg/60 border border-border rounded-lg px-2 py-1.5">
      <span className="text-[10px] uppercase tracking-wide text-fg-dim mr-1">Tagged</span>
      {selected.map((c) => (
        <span
          key={c.id}
          className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-accent/15 text-[var(--inf-accent-text,var(--color-accent))] border border-accent/30 text-[11px]"
          title={c.username ? `@${c.username}` : c.name}
        >
          <span className="truncate max-w-[10rem]">{c.name}</span>
          <button
            type="button"
            onClick={() => onChange(selected.filter((x) => x.id !== c.id))}
            className="text-[var(--inf-accent-text,var(--color-accent))]/70 hover:text-[var(--inf-accent-text,var(--color-accent))]"
            aria-label={`Remove ${c.name}`}
            title={`Remove ${c.name}`}
          >
            ✕
          </button>
        </span>
      ))}
    </div>
  );
});
