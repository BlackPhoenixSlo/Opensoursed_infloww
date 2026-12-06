"use client";

import { type PointerEvent, useEffect, useRef } from "react";

import { fmtDuration } from "@/lib/format";
import { cn } from "@/lib/utils";
import { dispatchScrub, scrubFraction, type ScrubState } from "./tileScrub";

const TAP_SLOP_PX = 8;
const HOVER_BLUR = "blur-md group-hover/scrub:blur-none transition-[filter] duration-200";

export function TileScrubVideo({ id, src, still, scrub, blurCls }: {
  id: number; src: string; still: string | null; scrub: ScrubState; blurCls?: string;
}) {
  const ref = useRef<HTMLVideoElement | null>(null);
  const pending = useRef<number | null>(null);
  const press = useRef<{ x: number; moved: boolean; type: string } | null>(null);
  const close = () => dispatchScrub({ type: "close", id });
  const blur = blurCls?.includes("hover:blur-none") ? HOVER_BLUR : blurCls;

  useEffect(() => {
    const el = ref.current;
    if (el && !el.getAttribute("src")) el.setAttribute("src", src);
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      dispatchScrub({ type: "close", id });
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      if (el) {
        el.pause();
        el.removeAttribute("src");
        el.load();
      }
    };
  }, [id, src]);

  const seekTo = (t: number) => {
    const el = ref.current;
    if (!el) return;
    if (el.seeking) pending.current = t;
    else el.currentTime = t;
  };
  const scrubAt = (e: PointerEvent<HTMLDivElement>) => {
    const el = ref.current;
    if (!el || !(el.duration > 0)) return;
    const r = e.currentTarget.getBoundingClientRect();
    const t = scrubFraction(e.clientX, r.left, r.width) * el.duration;
    dispatchScrub({ type: "seek", id, at: t });
    seekTo(t);
  };

  return (
    <div
      data-testid="tile-scrub"
      className="group/scrub absolute inset-0 z-20 touch-pan-y bg-black cursor-ew-resize"
      onClick={(e) => {
        e.stopPropagation();
        const p = press.current;
        press.current = null;
        if (p && p.type !== "mouse" && !p.moved) close();
      }}
      onDoubleClick={(e) => e.stopPropagation()}
      onPointerDown={(e) => {
        e.stopPropagation();
        press.current = { x: e.clientX, moved: false, type: e.pointerType };
        if (e.pointerType === "mouse") e.currentTarget.setPointerCapture?.(e.pointerId);
        scrubAt(e);
      }}
      onPointerMove={(e) => {
        const p = press.current;
        if (p && Math.abs(e.clientX - p.x) > TAP_SLOP_PX) p.moved = true;
        if (p || e.pointerType === "mouse") scrubAt(e);
      }}
      onPointerUp={(e) => { if (e.pointerType === "mouse") press.current = null; }}
      onPointerCancel={() => { press.current = null; }}
      onPointerLeave={(e) => { if (e.pointerType === "mouse" && !press.current) close(); }}
    >
      <video
        ref={ref}
        src={src}
        muted
        playsInline
        preload="metadata"
        onLoadedMetadata={(e) => {
          dispatchScrub({ type: "meta", id, duration: e.currentTarget.duration });
          if (e.currentTarget.currentTime === 0) e.currentTarget.currentTime = 0.01;
        }}
        onLoadedData={() => dispatchScrub({ type: "frame", id })}
        onSeeked={() => {
          dispatchScrub({ type: "frame", id });
          const t = pending.current;
          pending.current = null;
          if (t != null) seekTo(t);
        }}
        onError={close}
        className={cn("w-full h-full object-cover pointer-events-none", blur)}
      />
      {!scrub.frame && still && (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={still} alt="" aria-hidden className={cn("absolute inset-0 w-full h-full object-cover pointer-events-none", blur)} />
      )}
      {!scrub.frame && <div aria-hidden className="scrub-shimmer pointer-events-none" />}
      <span className="absolute top-1 left-1 bg-black/60 text-white text-[10px] px-1 py-0.5 rounded tabular-nums pointer-events-none">
        {fmtDuration(scrub.at) || "0:00"} / {fmtDuration(scrub.duration) || "…"}
      </span>
      <span
        role="button"
        tabIndex={-1}
        aria-label="Close scrub"
        title="Close (Esc)"
        onPointerDown={(e) => e.stopPropagation()}
        onClick={(e) => { e.stopPropagation(); close(); }}
        className="absolute top-1 right-1 grid place-items-center w-6 h-6 [@media(hover:none)]:w-9 [@media(hover:none)]:h-9 rounded-full bg-black/60 hover:bg-black/85 text-white text-xs cursor-pointer select-none"
      >
        ✕
      </span>
      <div aria-hidden className="absolute bottom-0 inset-x-0 h-1 bg-white/25 pointer-events-none">
        <div className="h-full bg-accent" style={{ width: scrub.duration > 0 ? `${(scrub.at / scrub.duration) * 100}%` : 0 }} />
      </div>
    </div>
  );
}

export function ScrubChip({ onOpen, className }: { onOpen: () => void; className?: string }) {
  return (
    <span
      role="button"
      tabIndex={-1}
      aria-label="Scrub video"
      title="Load the 240p video here, then drag across it"
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => { e.stopPropagation(); onOpen(); }}
      onDoubleClick={(e) => e.stopPropagation()}
      className={cn(
        "absolute right-1 z-10 hidden group-hover/tile:grid [@media(hover:none)]:grid place-items-center rounded bg-black/60 hover:bg-black/85 text-white text-[10px] px-1.5 py-0.5 [@media(hover:none)]:min-h-[40px] [@media(hover:none)]:px-3 [@media(hover:none)]:text-[12px] cursor-pointer select-none whitespace-nowrap",
        className,
      )}
    >
      ⇆ Scrub
    </span>
  );
}
