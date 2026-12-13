"use client";


import { useCallback, useEffect, useReducer, useRef } from "react";

import { cn } from "@/lib/utils";
import { GIF_LOOP_INIT, MAX_GIF_LOOPS, gifLoopReducer, gifMounted, gifSlots, gifVisible } from "./vaultGifLoopState";

const slots = gifSlots(MAX_GIF_LOOPS);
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

function reducedMotion(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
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
    if (!el || !el.getAttribute("src")) return;
    if (want.current && !document.hidden) el.play().catch(() => {});
    else el.pause();
  }, []);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const me = {};
    const grant = () => {
      want.current = true;
      dispatch({ type: "attach" });
      sync();
    };
    const leave = () => {
      slots.release(me);
      if (!want.current) return;
      want.current = false;
      releaseVideo(el);
      dispatch({ type: "detach" });
    };
    const set = (on: boolean) => {
      if (!on) leave();
      else if (slots.acquire(me, grant)) grant();
    };
    const offVis = subscribeVis(sync);
    let stop = () => {};
    if (reducedMotion()) {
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
