"use client";

import { useLayoutEffect, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { RefreshCw } from "lucide-react";

import { POPUP_Z, useHydrated, usePortalOwner } from "@/hooks/usePopupDismiss";
import { anchorPanel, type PopoverCoords } from "@/lib/anchorPanel";
import { relay } from "@/lib/relay";
import type { FanId } from "@/lib/fanId";
import type { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import { useInflowwPalette } from "./InflowwPalette";
import { MENU_BOX } from "./MenuParts";

export type CopilotMode = "casual" | "reengage" | "tip_request" | "sexting";

export const COPILOT_MODES: { id: CopilotMode; label: string }[] = [
  { id: "casual", label: "Casual" },
  { id: "reengage", label: "Re-engage" },
  { id: "tip_request", label: "Tip request" },
  { id: "sexting", label: "Sexting" },
];

interface SuggestResponse {
  mode: CopilotMode;
  suggestions: string[];
}

export function CopilotPanel({
  accountId, fanId, onPick, onClose, control, ours, anchorRef, rootRef, panelRef,
}: {
  accountId: string | null;
  fanId: FanId | null;
  onPick: (text: string) => void;
  onClose: () => void;
  control?: string;
  ours: typeof MP.ours.CopilotPicker;
  anchorRef: RefObject<HTMLButtonElement | null>;
  rootRef: RefObject<HTMLDivElement | null>;
  panelRef: RefObject<HTMLDivElement | null>;
}) {
  const hydrated = useHydrated();
  const palette = useInflowwPalette();
  const [coords, setCoords] = useState<PopoverCoords | null>(null);
  usePortalOwner(panelRef, rootRef, true);

  useLayoutEffect(() => {
    const update = () => {
      const r = anchorRef.current?.getBoundingClientRect();
      if (!r) return;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      setCoords(anchorPanel(r, { width: Math.min(320, vw - 16), height: 384 }, { width: vw, height: vh }, "right"));
    };
    update();
    const onScroll = (e: Event) => {
      if (panelRef.current && e.target instanceof Node && panelRef.current.contains(e.target)) return;
      update();
    };
    window.addEventListener("resize", update);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [anchorRef, panelRef]);

  const [mode, setMode] = useState<CopilotMode | null>(null);
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function generate(next: CopilotMode, avoid: string[]) {
    if (!accountId || fanId == null) return;
    setMode(next);
    setLoading(true);
    setError(null);
    setSuggestions([]);
    try {
      const res = await relay.post<SuggestResponse>(
        `/admin/copilot/${accountId}/${fanId}/suggest`,
        { mode: next, avoid },
        { accountId },
      );
      setSuggestions(res.suggestions ?? []);
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : "AI Copilot failed. Try again.");
    } finally {
      setLoading(false);
    }
  }

  function pickMode(next: CopilotMode) {
    if (loading || (next === mode && suggestions.length > 0)) return;
    void generate(next, []);
  }

  const panel = (
    <div
      ref={panelRef}
      role="region"
      aria-label="AI Copilot"
      style={coords ? {
        ...palette,
        top: coords.top,
        bottom: coords.bottom,
        right: coords.right,
        left: coords.left,
        maxHeight: coords.maxHeight,
      } : palette}
      className={cn(MENU_BOX, ours.panel, "overflow-y-auto", coords ? cn("fixed", POPUP_Z) : "absolute bottom-full z-50")}
    >
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Reply style">
        {COPILOT_MODES.map((m) => (
          <button
            key={m.id}
            type="button"
            data-oi-control={control}
            aria-pressed={mode === m.id}
            disabled={loading}
            onClick={() => pickMode(m.id)}
            className={cn(
              "px-2.5 py-1 rounded-full border text-xs disabled:opacity-60",
              mode === m.id
                ? "border-accent bg-accent/15 text-accent"
                : "border-border text-fg-dim hover:text-fg hover:border-accent",
            )}
          >
            {m.label}
          </button>
        ))}
      </div>

      <div className="mt-2 space-y-1">
        {!mode && !loading && (
          <div className="text-fg-dim p-1">Pick a style to get 3 replies for this chat.</div>
        )}
        {loading && <div className="text-fg-dim p-1" role="status">Generating…</div>}
        {error && <div className="text-err p-1" role="alert">{error}</div>}
        {suggestions.map((s, i) => (
          <button
            key={`${i}:${s}`}
            type="button"
            data-oi-control={control}
            onClick={() => {
              onPick(s);
              onClose();
            }}
            className="block w-full text-left px-2 py-1.5 rounded border border-border hover:bg-bg-elev-1 hover:border-accent whitespace-pre-wrap leading-snug text-fg"
          >
            {s}
          </button>
        ))}
      </div>

      {mode && !loading && (
        <div className="mt-2 flex justify-end">
          <button
            type="button"
            data-oi-control={control}
            onClick={() => void generate(mode, suggestions)}
            className="flex items-center gap-1 px-2 py-1 rounded text-fg-dim hover:text-fg hover:bg-bg-elev-1"
          >
            <RefreshCw aria-hidden className={ours.regenerateIcon} />
            Regenerate
          </button>
        </div>
      )}
    </div>
  );

  return hydrated ? createPortal(panel, document.body) : panel;
}
