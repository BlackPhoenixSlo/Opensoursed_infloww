"use client";

import { memo, useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { MessageCircle } from "lucide-react";

import { useHoverIntent } from "@/hooks/useHoverIntent";
import { usePopupDismiss } from "@/hooks/usePopupDismiss";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { cn } from "@/lib/utils";
import type { SlashController } from "./ComposerInput";
import { PILL, PILL_ICON, PILL_LABEL } from "./ComposerToolbar";
import { templatePickerMod } from "./chatChunks";
import { scriptsPopoverMod } from "./scriptsPopoverChunk";
import type { TemplatePickerProps } from "./TemplatePicker";

const noopSubscribe = () => () => {};
const getNull = () => null;

export const LazyTemplatePicker = memo(function LazyTemplatePicker({
  onWarm,
  slashController,
  ...props
}: Omit<TemplatePickerProps, "slashQuery" | "onSlashClose"> & { onWarm?: () => void; slashController?: SlashController }) {
  const slashQuery = useSyncExternalStore(
    slashController?.subscribe ?? noopSubscribe,
    slashController?.get ?? getNull,
    getNull,
  );
  const onSlashClose = slashController?.dismiss;
  const hover = useHoverIntent(onWarm);
  const [pillClicks, setPillClicks] = useState(0);
  const [engaged, setEngaged] = useState(() => slashQuery != null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const rectRef = useRef<DOMRect | null>(null);
  const rectMetaRef = useRef({ at: 0, vw: 0, vh: 0 });
  const toggleRef = useRef<((rect?: DOMRect | null) => void) | null>(null);
  const isPhoneSheet = () =>
    !!props.messagesPro && typeof window !== "undefined" && typeof window.matchMedia === "function"
    && window.matchMedia("(max-width: 767.98px)").matches;
  const hasFreshRect = () =>
    !!rectRef.current
    && Date.now() - rectMetaRef.current.at <= 500
    && typeof window !== "undefined"
    && rectMetaRef.current.vw === window.innerWidth
    && rectMetaRef.current.vh === window.innerHeight;
  const captureRect = () => {
    if (isPhoneSheet()) {
      rectRef.current = null;
      rectMetaRef.current = { at: 0, vw: 0, vh: 0 };
      return null;
    }
    const rect = buttonRef.current?.getBoundingClientRect() ?? null;
    rectRef.current = rect;
    rectMetaRef.current = {
      at: Date.now(),
      vw: typeof window !== "undefined" ? window.innerWidth : 0,
      vh: typeof window !== "undefined" ? window.innerHeight : 0,
    };
    return rect;
  };
  const preload = () => {
    preloadQuietly(templatePickerMod);
    if (props.messagesPro) preloadQuietly(scriptsPopoverMod);
  };
  useEffect(
    () => enqueueIdleChunks(props.messagesPro ? [templatePickerMod, scriptsPopoverMod] : [templatePickerMod], 2),
    [props.messagesPro],
  );
  useEffect(() => {
    if (slashQuery != null) {
      preloadQuietly(templatePickerMod);
      if (props.messagesPro) preloadQuietly(scriptsPopoverMod);
      if (!engaged) setEngaged(true);
    }
  }, [slashQuery, props.messagesPro, engaged]);
  const active = pillClicks > 0 || engaged;
  const mod = useLazyModule(templatePickerMod, active);
  const slashPending = slashQuery != null;
  const closePending = useCallback((sticky = false) => {
    if (slashPending) onSlashClose?.(sticky);
    else setPillClicks(0);
  }, [slashPending, onSlashClose]);
  usePopupDismiss(rootRef, !mod && (pillClicks % 2 === 1 || slashPending), closePending, {
    onEscape: () => closePending(true),
  });

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        onPointerEnter={() => {
          preload();
          hover.enter();
          captureRect();
        }}
        onPointerLeave={hover.leave}
        onFocus={preload}
        onPointerDown={() => {
          preload();
          onWarm?.();
          if (!hasFreshRect()) captureRect();
        }}
        onClick={(e) => {
          preload();
          const rect = isPhoneSheet()
            ? null
            : (e.detail > 0 && hasFreshRect() ? rectRef.current : captureRect());
          if (toggleRef.current) toggleRef.current(rect);
          else setPillClicks((n) => n + 1);
        }}
        disabled={!props.accountId}
        title="Insert saved template"
        className={cn(PILL, "bg-[var(--inf-scripts-pill,var(--color-bg-elev-2))] text-[var(--inf-accent-text,var(--color-accent))]")}
      >
        <MessageCircle {...PILL_ICON} />
        <span className={PILL_LABEL}>Scripts</span>
      </button>
      {active && mod && (
        <mod.TemplatePicker
          {...props}
          slashQuery={slashQuery}
          onSlashClose={onSlashClose}
          externalAnchor={{ rootRef, buttonRef, pillClicks, rectRef, toggleRef }}
        />
      )}
    </div>
  );
});
