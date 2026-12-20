"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Bot } from "lucide-react";

import { usePopupDismiss } from "@/hooks/usePopupDismiss";
import type { FanId } from "@/lib/fanId";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { PILL, PILL_ICON, PILL_LABEL } from "./ComposerToolbar";
import type { CopilotMode } from "./CopilotPanel";

export type { CopilotMode };

const copilotPanelMod = lazyModule(() => import("./CopilotPanel"));

export interface CopilotPickerProps {
  accountId: string | null;
  fanId: FanId | null;
  onPick: (text: string) => void;
  control?: string;
}

export function CopilotPicker({ accountId, fanId, onPick, control }: CopilotPickerProps) {
  const [open, setOpen] = useState(false);
  if (open && fanId == null) setOpen(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const panelMod = useLazyModule(copilotPanelMod, open);
  const preload = () => preloadQuietly(copilotPanelMod);
  useEffect(() => enqueueIdleChunks([copilotPanelMod], 3), []);

  const close = useCallback(() => setOpen(false), []);
  usePopupDismiss(rootRef, open, close, { extraRefs: [panelRef] });

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        data-oi-control={control}
        disabled={fanId == null}
        onPointerEnter={preload}
        onFocus={preload}
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        title="AI Copilot"
        className={cn(PILL, "bg-[var(--inf-ai-pill,var(--color-bg-elev-2))] text-[var(--inf-accent-text,var(--color-accent))]")}
      >
        <Bot {...PILL_ICON} />
        <span className={PILL_LABEL}>AI</span>
      </button>
      {open && panelMod && (
        <panelMod.CopilotPanel
          accountId={accountId}
          fanId={fanId}
          onPick={onPick}
          onClose={close}
          control={control}
          ours={MP.ours.CopilotPicker}
          anchorRef={buttonRef}
          rootRef={rootRef}
          panelRef={panelRef}
        />
      )}
    </div>
  );
}
