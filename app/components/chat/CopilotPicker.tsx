"use client";

import { useEffect, useRef, useState } from "react";
import { Bot } from "lucide-react";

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
  const rootRef = useRef<HTMLDivElement | null>(null);
  const panelMod = useLazyModule(copilotPanelMod, open);
  const preload = () => preloadQuietly(copilotPanelMod);
  useEffect(() => enqueueIdleChunks([copilotPanelMod], 3), []);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (rootRef.current?.contains(e.target as Node)) return;
      setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open]);

  return (
    <div ref={rootRef} className="relative">
      <button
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
          onClose={() => setOpen(false)}
          control={control}
          ours={MP.ours.CopilotPicker}
        />
      )}
    </div>
  );
}
