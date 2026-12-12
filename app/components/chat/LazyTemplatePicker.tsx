"use client";

import { useEffect, useRef, useState } from "react";
import { MessageCircle } from "lucide-react";

import { onIdle } from "@/lib/idle";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { cn } from "@/lib/utils";
import { PILL, PILL_ICON, PILL_LABEL } from "./ComposerToolbar";
import { scriptsPopoverMod } from "./scriptsPopoverChunk";
import type { TemplatePickerProps } from "./TemplatePicker";

const templatePickerMod = lazyModule(() => import("./TemplatePicker"));

export function LazyTemplatePicker(props: TemplatePickerProps) {
  const [pillClicks, setPillClicks] = useState(0);
  const [engaged, setEngaged] = useState(() => props.slashQuery != null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const preload = () => {
    preloadQuietly(templatePickerMod);
    if (props.messagesPro) preloadQuietly(scriptsPopoverMod);
  };
  useEffect(() => onIdle(() => {
    preloadQuietly(templatePickerMod);
    if (props.messagesPro) preloadQuietly(scriptsPopoverMod);
  }, 3000), [props.messagesPro]);
  useEffect(() => {
    if (props.slashQuery != null) {
      preloadQuietly(templatePickerMod);
      if (props.messagesPro) preloadQuietly(scriptsPopoverMod);
      if (!engaged) setEngaged(true);
    }
  }, [props.slashQuery, props.messagesPro, engaged]);
  const active = pillClicks > 0 || engaged;
  const mod = useLazyModule(templatePickerMod, active);
  const slashPending = props.slashQuery != null;
  const onSlashClose = props.onSlashClose;
  useEffect(() => {
    if (mod || (pillClicks % 2 === 0 && !slashPending)) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      if (slashPending) onSlashClose?.();
      else setPillClicks(0);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [mod, pillClicks, slashPending, onSlashClose]);

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        onPointerEnter={preload}
        onFocus={preload}
        onPointerDown={preload}
        onClick={() => {
          preload();
          setPillClicks((n) => n + 1);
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
          externalAnchor={{ rootRef, buttonRef, pillClicks }}
        />
      )}
    </div>
  );
}
