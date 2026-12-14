"use client";

import { type PointerEvent, useEffect, useReducer, useRef } from "react";

import { fmtDuration } from "@/lib/format";
import { cn } from "@/lib/utils";
import { proxyImage } from "@/lib/mediaUrl";
import { releaseVideo } from "./VaultGifLoop";
import { IDLE, scrubFraction, scrubReducer, useScrubOwner } from "./tileScrub";

const TAP_SLOP_PX = 8;
const HOVER_BLUR = "blur-md group-hover/scrub:blur-none transition-[filter] duration-200";

export function useTileScrubSlot({ id, rawSrc, accountId, still, blurCls, disabled, stopHover }: {
  id: number; rawSrc: string | null; accountId: string | null; still: string | null;
  blurCls?: string; disabled?: boolean; stopHover: () => void;
}) {
  const { live, open, close } = useScrubOwner();
  const canBuild = !!rawSrc && !!accountId;
  const src = canBuild && !disabled ? proxyImage(rawSrc, accountId, id) : "";
  useEffect(() => close, [close, src]);
  const slot = !src ? null : live ? (
    <TileScrubVideo key={src} src={src} still={still} close={close} blurCls={blurCls} />
  ) : (
    <ScrubChip onOpen={() => { stopHover(); open(); }} />
  );
  return { live: live && !!src, canBuild, slot };
}

export function TileScrubVideo({ src, still, close, blurCls }: {
  src: string; still: string | null; close: () => void; blurCls?: string;
}) {
  const ref = useRef<HTMLVideoElement | null>(null);
  const pending = useRef<number | null>(null);
  const press = useRef<{ x: number; moved: boolean; type: string } | null>(null);
  const [scrub, dispatch] = useReducer(scrubReducer, IDLE);
  const blur = blurCls?.includes("hover:blur-none") ? HOVER_BLUR : blurCls;

  useEffect(() => {
    const el = ref.current;
    if (el && !el.getAttribute("src")) el.setAttribute("src", src);
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      const dialog = e.target instanceof Element ? e.target.closest('[role="dialog"]') : null;
      if (dialog && dialog !== el?.closest('[role="dialog"]')) return;
      e.stopPropagation();
      close();
    };
    const onVis = () => {
      if (document.hidden) close();
    };
    window.addEventListener("keydown", onKey, true);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      document.removeEventListener("visibilitychange", onVis);
      if (el) releaseVideo(el);
    };
  }, [close, src]);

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
    dispatch({ type: "seek", at: t });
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
      onKeyDown={(e) => e.stopPropagation()}
      onKeyUp={(e) => e.stopPropagation()}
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
          dispatch({ type: "meta", duration: e.currentTarget.duration });
          if (e.currentTarget.currentTime === 0) e.currentTarget.currentTime = 0.01;
        }}
        onLoadedData={() => dispatch({ type: "frame" })}
        onSeeked={() => {
          dispatch({ type: "frame" });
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
      <button
        type="button"
        aria-label="Close scrub"
        title="Close (Esc)"
        onPointerDown={(e) => e.stopPropagation()}
        onClick={(e) => { e.stopPropagation(); close(); }}
        className="absolute top-1 right-1 grid place-items-center w-6 h-6 [@media(hover:none)]:w-9 [@media(hover:none)]:h-9 rounded-full bg-black/60 hover:bg-black/85 text-white text-xs cursor-pointer select-none"
      >
        ✕
      </button>
      <div aria-hidden className="absolute bottom-0 inset-x-0 h-1 bg-white/25 pointer-events-none">
        <div className="h-full bg-accent" style={{ width: scrub.duration > 0 ? `${(scrub.at / scrub.duration) * 100}%` : 0 }} />
      </div>
    </div>
  );
}

function ScrubChip({ onOpen }: { onOpen: () => void }) {
  return (
    <button
      type="button"
      aria-label="Scrub video"
      title="Load the video here, then drag across it"
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => { e.stopPropagation(); onOpen(); }}
      onDoubleClick={(e) => e.stopPropagation()}
      onKeyDown={(e) => { if (e.key !== "Escape") e.stopPropagation(); }}
      onKeyUp={(e) => e.stopPropagation()}
      className={cn(
        "absolute right-1 z-10 grid opacity-0 pointer-events-none group-hover/tile:opacity-100 group-hover/tile:pointer-events-auto group-focus-within/tile:opacity-100 group-focus-within/tile:pointer-events-auto [@media(hover:none)]:opacity-100 [@media(hover:none)]:pointer-events-auto place-items-center rounded bg-black/60 hover:bg-black/85 text-white text-[10px] px-1.5 py-0.5 [@media(hover:none)]:min-h-[40px] [@media(hover:none)]:px-3 [@media(hover:none)]:text-[12px] cursor-pointer select-none whitespace-nowrap",
        "bottom-6 [@media(hover:none)]:bottom-[48px]",
      )}
    >
      ⇆ Scrub
    </button>
  );
}
