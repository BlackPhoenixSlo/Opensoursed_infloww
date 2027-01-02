"use client";


import { memo, useCallback, useRef, useState, type ReactNode } from "react";
import { Briefcase, CalendarDays, CircleDollarSign, Image as ImageIcon, Languages, SkipForward } from "lucide-react";

import { MP } from "@/lib/messagesPro";
import type { FanId } from "@/lib/fanId";
import { UPLOAD_ACCEPT } from "@/hooks/useComposerUploads";
import { useHoverIntent } from "@/hooks/useHoverIntent";
import { usePopupDismiss } from "@/hooks/usePopupDismiss";
import { useSendInflight } from "@/hooks/useSendMessage";
import { preloadQuietly } from "@/lib/lazyModule";
import { cn } from "@/lib/utils";
import { richTextEditorMod, vaultPickerMod } from "./chatChunks";
import { ppvSectionMod } from "./chatSurfaceChunks";
import { MENU_PANEL } from "./MenuParts";
import { NotWiredNote, useGreyTap } from "./NotWired";
import { useTranslationAllowed } from "@/lib/appliedSettings";

export const PILL = cn(
  MP.composer.pill,
  MP.ours.ComposerToolbar.pill,
  "flex items-center bg-accent/15 text-accent disabled:opacity-40 disabled:cursor-not-allowed",
);
export const PILL_ICON = { className: MP.composer.pillIcon, strokeWidth: 1.6, "aria-hidden": true } as const;
export const PILL_LABEL = MP.composer.pillLabel;

export const ROW_ICON = cn(
  MP.composer.buttonRowButton,
  "grid place-items-center hover:bg-bg-elev-1 disabled:opacity-40 disabled:cursor-not-allowed",
);

export const TOOLBAR_ICON = cn(
  MP.composer.toolbarButton,
  "grid place-items-center hover:bg-bg-elev-1 disabled:opacity-40 disabled:cursor-not-allowed",
);

const preloadPpv = () => preloadQuietly(ppvSectionMod);
const preloadVault = () => { preloadQuietly(ppvSectionMod); preloadQuietly(vaultPickerMod); };

export interface ComposerButtonRowProps {
  emoji: ReactNode;
  favourites: ReactNode;
  quick: ReactNode;
  ai: ReactNode;
  scripts: ReactNode;
  timed: ReactNode;
  ppvOpen: boolean;
  ppvHeld: boolean;
  disabled?: boolean;
  onTogglePpv: () => void;
  ppvOffReason?: string;
}

export const ComposerButtonRow = memo(function ComposerButtonRow({
  emoji, favourites, quick, ai, scripts, timed, ppvOpen, ppvHeld, disabled, onTogglePpv, ppvOffReason,
}: ComposerButtonRowProps) {
  const offTap = useGreyTap(ppvOffReason);
  return (
    <div
      role="toolbar"
      aria-label="Composer buttons"
      className={cn(MP.composer.buttonRow, "flex flex-nowrap items-center min-w-0 border-[var(--inf-rule,var(--color-border))]")}
    >
      {emoji}
      {favourites}
      {quick}
      <div className={cn(MP.composer.buttonRowEnd, "ml-auto flex flex-nowrap items-center")}>
        {ai}
        {scripts}
        <span className="relative inline-flex">
          <button
            type="button"
            data-track="ppv"
            disabled={disabled && !ppvOffReason}
            aria-pressed={ppvOpen}
            {...(offTap.props ?? {
              // aria-disabled, not disabled: hover and focus still show why.
              "aria-disabled": ppvHeld || undefined,
              onPointerEnter: preloadPpv,
              onFocus: preloadPpv,
              onPointerDown: preloadPpv,
              onClick: ppvHeld ? undefined : onTogglePpv,
              title: ppvHeld
                ? "The PPV row stays open while it holds something; Clear empties and closes it"
                : "Price, lock text, attachments and send time for this message",
            })}
            className={cn(PILL, "text-[var(--inf-accent-text,var(--color-accent))]", ppvOpen && "bg-accent/25",
              ppvOffReason && "opacity-40 cursor-not-allowed")}
          >
            <CircleDollarSign {...PILL_ICON} /><span className={PILL_LABEL}>PPV</span>
          </button>
          <NotWiredNote open={offTap.open} className="bottom-full right-0 mb-1">{ppvOffReason}</NotWiredNote>
        </span>
        <div className={cn(MP.composer.timed, "flex")}>{timed}</div>
      </div>
    </div>
  );
});

export interface ComposerToolbarProps {
  gif: ReactNode;
  tag: ReactNode;
  vaultOn: boolean;
  vaultDisabled: boolean;
  scheduleOn: boolean;
  canSend: boolean;
  sendBlockedReason?: string | null;
  sendLabel: string;
  sendShort?: string;
  fanId: FanId;
  disabled?: boolean;
  onUploadFiles: (files: File[]) => void;
  onVault: () => void;
  onWarmVault?: () => void;
  onCalendar: () => void;
  onSend: () => void;
  onClear?: () => void;
  onSendNext?: () => void;
  jumpKey?: boolean;
  accountId: string | null;
  onToggleOutbound?: () => void;
  outboundOpen?: boolean;
  aa?: { on: boolean; onToggle: () => void } | null;
  mediaOffReason?: string;
}

export const ComposerToolbar = memo(function ComposerToolbar({
  gif, tag,
  vaultOn, vaultDisabled, scheduleOn, canSend, sendBlockedReason, sendLabel, sendShort, fanId, disabled,
  onUploadFiles, onVault, onWarmVault, onCalendar, onSend, onClear, onSendNext, jumpKey = false, accountId, onToggleOutbound, outboundOpen = false, aa, mediaOffReason,
}: ComposerToolbarProps) {
  const fileRef = useRef<HTMLInputElement | null>(null);
  const uploadTap = useGreyTap(mediaOffReason);
  const vaultTap = useGreyTap(mediaOffReason);
  const vaultHover = useHoverIntent(onWarmVault);
  const mediaOffClass = mediaOffReason && "opacity-40 cursor-not-allowed";
  return (
    <div
      role="toolbar"
      aria-label="Composer toolbar"
      className={cn(MP.composer.toolbar, "flex flex-wrap items-center")}
    >
      <span className="relative inline-flex">
        <button
          type="button"
          data-track="upload"
          disabled={vaultDisabled && !mediaOffReason}
          aria-label="Upload"
          {...(uploadTap.props ?? {
            onPointerEnter: preloadPpv,
            onFocus: preloadPpv,
            onPointerDown: preloadPpv,
            onClick: () => fileRef.current?.click(),
            title: "Upload from computer",
          })}
          className={cn(TOOLBAR_ICON, "text-fg-dim hover:text-fg", mediaOffClass)}
        >
          <Briefcase aria-hidden className={MP.composer.toolbarIcon} />
        </button>
        <NotWiredNote open={uploadTap.open} className="bottom-full left-0 mb-1">{mediaOffReason}</NotWiredNote>
      </span>
      <input
        ref={fileRef}
        type="file"
        multiple
        accept={UPLOAD_ACCEPT}
        aria-label="Upload from computer"
        tabIndex={-1}
        className="hidden"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length > 0) onUploadFiles(files);
        }}
      />
      <div className="hidden md:contents">{gif}</div>
      <span className="relative inline-flex">
        <button
          type="button"
          data-track="vault"
          disabled={vaultDisabled && !mediaOffReason}
          aria-label="Vault"
          {...(vaultTap.props ?? {
            onPointerEnter: () => { preloadVault(); vaultHover.enter(); },
            onPointerLeave: vaultHover.leave,
            onFocus: preloadVault,
            onPointerDown: () => { preloadVault(); onWarmVault?.(); },
            onClick: onVault,
            title: "Pick from vault",
          })}
          className={cn(TOOLBAR_ICON, vaultOn ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg", mediaOffClass)}
        >
          <ImageIcon aria-hidden className={MP.composer.toolbarIcon} />
        </button>
        <NotWiredNote open={vaultTap.open} className="bottom-full left-1/2 -translate-x-1/2 mb-1">{mediaOffReason}</NotWiredNote>
      </span>
      <button
        type="button"
        onPointerEnter={() => preloadQuietly(ppvSectionMod)}
        onFocus={() => preloadQuietly(ppvSectionMod)}
        onPointerDown={() => preloadQuietly(ppvSectionMod)}
        onClick={onCalendar}
        data-track="schedule"
        disabled={disabled}
        aria-label="Schedule"
        title="Schedule send for later"
        className={cn(TOOLBAR_ICON, scheduleOn ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg")}
      >
        <CalendarDays aria-hidden className={MP.composer.toolbarIcon} />
      </button>
      {tag}
      {aa && (
        <button
          type="button"
          onPointerEnter={() => preloadQuietly(richTextEditorMod)}
          onFocus={() => preloadQuietly(richTextEditorMod)}
          onClick={aa.onToggle}
          onMouseDown={(e) => e.preventDefault()}
          disabled={disabled}
          aria-pressed={aa.on}
          title={aa.on ? "Hide text formatting" : "Text formatting (bold, italic, colour, size)"}
          className={cn(TOOLBAR_ICON, MP.composer.aa,
            aa.on ? "text-[var(--inf-accent-text,var(--color-accent))] bg-accent/10" : "text-[var(--inf-composer-glyph,var(--color-fg-dim))]")}
        >
          Aa
        </button>
      )}
      <TranslateButton accountId={accountId} open={outboundOpen} onToggle={onToggleOutbound} />
      <div className="ml-auto self-end flex items-center gap-2">
        <InflightBadge accountId={accountId} fanId={fanId} />
        {onClear && (
          <button
            type="button"
            onClick={onClear}
            data-track="clear"
            disabled={disabled}
            aria-label="Clear message"
            title="Clear the message"
            className={cn(
              MP.composer.send,
              MP.ours.ComposerToolbar.send,
              MP.ours.ComposerToolbar.clear,
              "border-accent text-[var(--inf-accent-text,var(--color-accent))] bg-transparent hover:bg-accent/10",
              "focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/40",
            )}
          >
            Clear
          </button>
        )}
        {onSendNext && (
          <button
            type="button"
            onClick={onSendNext}
            disabled={!canSend}
            data-testid="send-next"
            data-track="send-next"
            aria-label={`${sendLabel} & next`}
            title={sendBlockedReason || `${sendLabel}, then the next fan (⌘/Ctrl+Enter)`}
            className={cn(
              MP.composer.send,
              MP.ours.ComposerToolbar.send,
              MP.ours.ComposerToolbar.sendNext,
              "inline-flex items-center justify-center",
              "focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/40",
              canSend
                ? "bg-accent/15 text-[var(--inf-accent-text,var(--color-accent))] hover:bg-accent/25"
                : "bg-[var(--inf-send-idle,var(--color-bg-elev-2))] text-[var(--inf-send-idle-text,var(--color-fg-dim))] cursor-not-allowed",
            )}
          >
            <SkipForward aria-hidden data-testid="send-next-icon" className="size-4 lg:hidden" />
            <span aria-hidden className="hidden lg:inline">{sendLabel} &amp; next</span>
          </button>
        )}
        <button
          type="button"
          onClick={onSend}
          data-track="send"
          disabled={!canSend}
          aria-label={sendShort ? sendLabel : undefined}
          title={sendBlockedReason || `Enter to send · Shift+Enter for newline${jumpKey ? " · ⌥/Alt+Enter to send, then the next unread" : ""}`}
          className={cn(
            MP.composer.send,
            MP.ours.ComposerToolbar.send,
            "focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/40",
            canSend
              ? "bg-accent hover:bg-accent-hover text-white"
              : "bg-[var(--inf-send-idle,var(--color-bg-elev-2))] text-[var(--inf-send-idle-text,var(--color-fg-dim))] cursor-not-allowed",
          )}
        >
          {sendShort ? (
            <>
              <span aria-hidden className="sm:hidden">{sendShort}</span>
              <span aria-hidden className="hidden sm:inline">{sendLabel}</span>
            </>
          ) : sendLabel}
        </button>
      </div>
    </div>
  );
});

export function usePopover() {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const close = useCallback(() => setOpen(false), []);
  usePopupDismiss(rootRef, open, close);
  return { open, setOpen, rootRef };
}

export const POP = cn(MENU_PANEL, MP.ours.ComposerToolbar.pop, "absolute bottom-full z-50 origin-bottom");
export const POP_START = cn(MENU_PANEL, MP.ours.ComposerToolbar.popStart, "absolute bottom-full z-50 origin-bottom-left");
export const POP_HEAD = cn(MP.menu.head, "uppercase text-fg-dim");
export const POP_ROW = cn(MP.menu.row, "flex items-center");
export const POP_PRIMARY = cn(
  MP.ours.ComposerToolbar.popPrimary,
  "bg-accent text-white hover:bg-accent-hover disabled:bg-bg-elev-2 disabled:text-fg-dim disabled:cursor-not-allowed",
);
const TURNED_OFF = "Translation is off for this Creator";

const InflightBadge = memo(function InflightBadge({
  accountId, fanId,
}: {
  accountId: string | null; fanId: FanId;
}) {
  const inflight = useSendInflight(accountId, fanId);
  if (inflight <= 0) return null;
  return <span className={cn(MP.ours.ComposerToolbar.inflight, "text-fg-dim")}>{inflight} sending…</span>;
});

function TranslateButton({ accountId, open, onToggle }: {
  accountId: string | null; open: boolean; onToggle?: () => void;
}) {
  const locked = !useTranslationAllowed(accountId);
  return (
    <button
      type="button"
      onClick={onToggle}
      disabled={locked || !onToggle}
      aria-label="Translation"
      aria-pressed={open}
      title={locked ? TURNED_OFF : "Translation (⌥/Alt+T)"}
      className={cn(TOOLBAR_ICON, open ? "text-[var(--inf-accent-text,var(--color-accent))] bg-accent/10" : "text-fg-dim hover:text-fg")}
    >
      <Languages aria-hidden className={MP.composer.toolbarIcon} />
    </button>
  );
}
