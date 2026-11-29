"use client";

import { useState, type ReactNode } from "react";
import { ChevronLeft, ChevronRight, CircleSlash } from "lucide-react";

import { IfButton, IfCard } from "@/components/ui/infloww";
import { useSfw } from "@/hooks/useBlurMode";
import { cn } from "@/lib/utils";

import { favicon } from "./leakGoogle";
import { LEAK_KIND_ICON, Pill } from "./LeakList";
import { PREVIEW_LABEL } from "./leakPreview";
import { ThumbImage, useThumb } from "./LeakPreviewTiles";
import { dayLabel, viewerZone } from "./leakView";
import { SLIDER_LIVE, SLIDER_START, SLIDER_STEP, sliderText, type SlideLeak } from "./removalCompare";

const TAG = "absolute bottom-2 rounded-[5px] px-1.5 py-0.5 text-[11px] font-bold text-white";

function LiveThumb({ leak, accountId, scopeAccountId }: { leak: SlideLeak; accountId: string; scopeAccountId: string | null }) {
  const [sfwOn] = useSfw();
  const { view, admitted, loaded, fail } = useThumb(leak, sfwOn, false);
  return (
    <div data-live-thumb={leak.leakId} className="relative min-h-0 min-w-0 flex-1 overflow-hidden rounded-[4px] bg-[#2a2a2a]">
      <ThumbImage tile={{ ...leak, accountId }} view={view} admitted={admitted} scopeAccountId={scopeAccountId} onError={fail} onLoad={loaded} className="bg-[#2a2a2a] text-white/40" />
      {view.image && <span className="absolute inset-x-0 bottom-0 truncate bg-black/60 px-2 py-0.5 text-[10px] text-white/80">{PREVIEW_LABEL}</span>}
    </div>
  );
}

function LivePage({ leak, accountId, scopeAccountId }: { leak: SlideLeak; accountId: string; scopeAccountId: string | null }) {
  const Icon = LEAK_KIND_ICON[leak.kind];
  return (
    <div className="absolute inset-0 flex flex-col bg-[#121212] text-white">
      <div className="flex h-8 shrink-0 items-center gap-2 bg-[#1d1d1d] px-3 text-[12px]">
        <Icon className="h-3.5 w-3.5 shrink-0 text-[#ff4f8b]" aria-hidden />
        <span className="shrink-0 font-bold text-[#ff4f8b]">{leak.site}</span>
        <span className="min-w-0 truncate text-white/70">{leak.title}</span>
      </div>
      <div className="flex min-h-0 flex-1 gap-1.5 p-1.5">
        <LiveThumb leak={leak} accountId={accountId} scopeAccountId={scopeAccountId} />
      </div>
    </div>
  );
}

function RemovedPage({ site }: { site: string }) {
  return (
    <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-bg-elev-2 px-6 text-center text-fg">
      <CircleSlash className="h-8 w-8 text-muted" aria-hidden />
      <span className="text-[15px] font-bold">No longer available</span>
      <span className="text-[12px] text-muted">{site}</span>
    </div>
  );
}

export type SlideLayers = { label: string; live: ReactNode; removed: ReactNode };

export function RemovalSlider({ caption, className, ...p }: { caption: string; className?: string } & (
  | { variant: "top"; layers: SlideLayers }
  | { variant: "gone"; leak: SlideLeak; accountId: string; scopeAccountId: string | null }
)) {
  const top = p.variant === "top";
  const [pos, setPos] = useState(top ? SLIDER_LIVE : SLIDER_START);
  const removed = pos === 0;
  const at = `clamp(18px, ${pos}%, calc(100% - 18px))`;
  const label = p.variant === "top" ? p.layers.label : p.leak.site;
  return (
    <div className={className}>
      <div className={cn("relative overflow-hidden rounded-[10px] border border-border select-none", top ? "h-[340px] max-md:h-[280px]" : "h-[220px]")}
        style={{ touchAction: "pan-y" }}>
        {p.variant === "top" ? <div aria-hidden="true" className="absolute inset-0">{p.layers.live}</div>
          : <LivePage leak={p.leak} accountId={p.accountId} scopeAccountId={p.scopeAccountId} />}
        <div aria-hidden={top || undefined} className="absolute inset-0" style={{ clipPath: `inset(0 0 0 ${pos}%)` }}>
          {p.variant === "top" ? p.layers.removed : <RemovedPage site={p.leak.site} />}
        </div>
        {pos > 0 && <span className={cn(TAG, "left-2 bg-err")}>Live</span>}
        {pos < 100 ? <span className={cn(TAG, "right-2 bg-ok")}>Removed</span>
          : <span aria-hidden="true" className="pointer-events-none absolute top-1/2 right-12 flex -translate-y-1/2 items-center gap-0.5 rounded-[5px] bg-black/70 px-1.5 py-0.5 text-[11px] font-bold text-white">
            <ChevronLeft className="h-3 w-3" />Drag to see removed
          </span>}
        <span aria-hidden="true" className="pointer-events-none absolute inset-y-0 w-0.5 -translate-x-1/2 bg-accent" style={{ left: at }} />
        <span aria-hidden="true" className="pointer-events-none absolute top-1/2 grid h-9 w-9 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full bg-accent text-white shadow-md"
          style={{ left: at }}>
          <span className="flex"><ChevronLeft className="-mr-1 h-4 w-4" /><ChevronRight className="-ml-1 h-4 w-4" /></span>
        </span>
        <input type="range" min={0} max={100} step={SLIDER_STEP} value={pos} onChange={(e) => setPos(Number(e.target.value))}
          aria-label={`Before and after: ${label}`} aria-valuetext={sliderText(pos)}
          className="absolute inset-0 h-full w-full cursor-ew-resize opacity-0" />
      </div>
      <div className="mt-2.5 flex items-center gap-3">
        <IfButton size="lg" aria-pressed={removed} className="min-w-[132px]" onClick={() => setPos(removed ? 100 : 0)}>
          {removed ? "Show again" : "Preview removal"}
        </IfButton>
        <span className="min-w-0 text-[12px] text-muted">{caption}</span>
      </div>
    </div>
  );
}

export function SiteBadge({ site, className }: { site: string; className?: string }) {
  const f = favicon(site);
  return (
    <span aria-hidden="true" className={cn("grid h-[22px] w-[22px] shrink-0 place-items-center rounded-full text-[11px] font-bold text-white", className)}
      style={{ background: f.color }}>{f.letter}</span>
  );
}

export function GoneLeaks({ leaks, accountId, scopeAccountId }: {
  leaks: SlideLeak[]; accountId: string; scopeAccountId: string | null;
}) {
  if (!leaks.length) return null;
  const now = new Date();
  const tz = viewerZone();
  return (
    <IfCard aria-label="Gone" title="Gone" className="max-md:px-4">
      <ul className="mt-4 grid grid-cols-2 gap-x-4 gap-y-[18px] max-md:grid-cols-1">
        {leaks.map((l) => {
          const day = l.at && dayLabel(l.at, now, tz);
          return (
            <li key={l.key} data-gone-leak={l.leakId} className="min-w-0">
              <div className="mb-2 flex min-w-0 items-center gap-2">
                <SiteBadge site={l.site} />
                <span className="min-w-0 truncate text-[14px] font-medium text-fg">{l.site}</span>
                <Pill pill="gone" />
                {day && <span className="ml-auto shrink-0 text-[12px] text-muted">Gone {day}</span>}
              </div>
              <RemovalSlider variant="gone" leak={l} accountId={accountId} scopeAccountId={scopeAccountId} caption="Drag to compare" />
            </li>
          );
        })}
      </ul>
    </IfCard>
  );
}
