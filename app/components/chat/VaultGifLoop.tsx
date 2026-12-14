"use client";


import { useCallback, useEffect, useReducer, useRef } from "react";

import { cn } from "@/lib/utils";
import { GIF_LOOP_INIT, MAX_GIF_LOOPS, gifLoopReducer, gifMounted, gifSlots, gifVisible } from "./vaultGifLoopState";

const slots = gifSlots(MAX_GIF_LOOPS);
export const GIF_ATTACH_DELAY_MS = 180;
export const GIF_THUMBS_WAIT_CAP_MS = 1800;
const THUMB_POLL_MS = 80;
const visSyncs = new Set<() => void>();
const onVisChange = () => { for (const fn of [...visSyncs]) fn(); };
function subscribeVis(fn: () => void): () => void {
  if (visSyncs.size === 0) document.addEventListener("visibilitychange", onVisChange);
  visSyncs.add(fn);
  return () => {
    visSyncs.delete(fn);
    if (visSyncs.size === 0) document.removeEventListener("visibilitychange", onVisChange);
  };
}

let sharedIo: IntersectionObserver | null = null;
const ioCallbacks = new Map<Element, (visible: boolean) => void>();
function observeGif(el: Element, cb: (visible: boolean) => void): () => void {
  if (typeof IntersectionObserver === "undefined") return () => {};
  if (!sharedIo) {
    sharedIo = new IntersectionObserver((entries) => {
      for (const e of entries) ioCallbacks.get(e.target)?.(e.isIntersecting);
    });
  }
  ioCallbacks.set(el, cb);
  sharedIo.observe(el);
  return () => {
    ioCallbacks.delete(el);
    sharedIo?.unobserve(el);
    if (ioCallbacks.size === 0 && sharedIo) {
      sharedIo.disconnect();
      sharedIo = null;
    }
  };
}

function hoverOnlyLoop(): boolean {
  if (typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return true;
  const nav = typeof navigator !== "undefined" ? (navigator as Navigator & { connection?: { saveData?: boolean } }) : null;
  return nav?.connection?.saveData === true;
}

function visibleThumbsPending(el: HTMLElement): boolean {
  const root = el.closest('[role="dialog"]') ?? el.parentElement?.parentElement;
  if (!root) return false;
  const vh = typeof window !== "undefined" ? window.innerHeight : 0;
  const vw = typeof window !== "undefined" ? window.innerWidth : 0;
  const imgs = root.querySelectorAll("img");
  for (let i = 0; i < imgs.length; i++) {
    const img = imgs[i];
    if (!img.getAttribute("src") || img.complete) continue;
    if (vh > 0 && vw > 0) {
      const r = img.getBoundingClientRect();
      if (r.width === 0 && r.height === 0) {
        if (img.loading === "lazy") continue;
      } else if (r.bottom <= 0 || r.top >= vh || r.right <= 0 || r.left >= vw) {
        continue;
      }
    } else if (img.loading === "lazy") {
      continue;
    }
    return true;
  }
  return false;
}

// load() after dropping src makes the browser free the decoder and buffers.
export function releaseVideo(el: HTMLVideoElement): void {
  el.pause();
  if (!el.getAttribute("src")) return;
  el.removeAttribute("src");
  el.load();
}

export function VaultGifLoop({ src, className }: { src: string; className?: string }) {
  const [state, dispatch] = useReducer(gifLoopReducer, GIF_LOOP_INIT);
  const ref = useRef<HTMLVideoElement | null>(null);
  const want = useRef(false);
  const mounted = gifMounted(state);

  const sync = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    if (want.current && !document.hidden) {
      if (el.getAttribute("src")) el.play().catch(() => {});
      else dispatch({ type: "attach" });
    } else if (el.getAttribute("src")) {
      releaseVideo(el);
      dispatch({ type: "detach" });
    }
  }, []);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const me = {};
    let delayTimer: number | null = null;
    const clearDelay = () => {
      if (delayTimer != null) {
        window.clearTimeout(delayTimer);
        delayTimer = null;
      }
    };
    const grant = () => {
      want.current = true;
      if (!document.hidden) dispatch({ type: "attach" });
    };
    const leave = () => {
      clearDelay();
      slots.release(me);
      if (!want.current) return;
      want.current = false;
      releaseVideo(el);
      dispatch({ type: "detach" });
    };
    const hoverOnly = hoverOnlyLoop();
    const acquireWhenReady = (deadline: number) => {
      delayTimer = null;
      if (!hoverOnly && Date.now() < deadline && visibleThumbsPending(el)) {
        delayTimer = window.setTimeout(() => acquireWhenReady(deadline), THUMB_POLL_MS);
        return;
      }
      if (slots.acquire(me, grant)) grant();
    };
    const set = (on: boolean) => {
      if (!on) {
        leave();
      } else if (!want.current && delayTimer == null) {
        const deadline = Date.now() + GIF_THUMBS_WAIT_CAP_MS;
        delayTimer = window.setTimeout(() => acquireWhenReady(deadline), GIF_ATTACH_DELAY_MS);
      }
    };
    const offVis = subscribeVis(sync);
    let stop = () => {};
    if (hoverOnly) {
      const tile = el.parentElement;
      if (tile) {
        const enter = (e: PointerEvent) => { if (e.pointerType !== "touch") set(true); };
        const out = () => set(false);
        tile.addEventListener("pointerenter", enter);
        tile.addEventListener("pointerleave", out);
        stop = () => {
          tile.removeEventListener("pointerenter", enter);
          tile.removeEventListener("pointerleave", out);
        };
      }
    } else {
      stop = observeGif(el, set);
    }
    return () => {
      stop();
      offVis();
      leave();
    };
  }, [sync, mounted]);

  useEffect(() => {
    if (state.attached) sync();
    else if (ref.current) releaseVideo(ref.current);
  }, [state.attached, sync]);

  if (!mounted) return null;
  return (
    <video
      ref={ref}
      data-gif-loop
      src={state.attached ? src : undefined}
      muted
      loop
      playsInline
      preload={state.attached ? "auto" : "none"}
      onPlaying={() => dispatch({ type: "playing" })}
      onPause={() => dispatch({ type: "paused" })}
      onError={() => dispatch({ type: "error" })}
      className={cn("absolute inset-0 w-full h-full object-cover pointer-events-none", className,
        !gifVisible(state) && "opacity-0")}
    />
  );
}
