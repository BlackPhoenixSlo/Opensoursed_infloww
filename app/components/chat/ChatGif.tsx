"use client";

import { useEffect, useRef, useState } from "react";

import { giphyUrl } from "@/lib/ofMedia";
import { cn } from "@/lib/utils";

const visListeners = new Set<() => void>();
const onVisChange = () => {
  for (const fn of [...visListeners]) fn();
};

function subscribeVis(fn: () => void): () => void {
  if (visListeners.size === 0) document.addEventListener("visibilitychange", onVisChange);
  visListeners.add(fn);
  return () => {
    visListeners.delete(fn);
    if (visListeners.size === 0) document.removeEventListener("visibilitychange", onVisChange);
  };
}

let sharedIo: IntersectionObserver | null = null;
const ioCallbacks = new Map<Element, (visible: boolean) => void>();

function observeBox(el: Element, cb: (visible: boolean) => void): () => void {
  if (typeof IntersectionObserver === "undefined") {
    cb(true);
    return () => {};
  }
  if (!sharedIo) {
    sharedIo = new IntersectionObserver((entries) => {
      for (const e of entries) ioCallbacks.get(e.target)?.(e.isIntersecting);
    }, { rootMargin: "200px" });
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

export function giphyDisplayUrl(giphyId: string): string {
  if (/^https?:\/\//i.test(giphyId)) return giphyId;
  return `https://media.giphy.com/media/${giphyId}/200w.gif`;
}

type GifPhase = "inactive" | "loading" | "loaded";

export function ViewportGif({
  src,
  alt = "GIF",
  className,
  fallbackHeight = 120,
}: {
  src: string;
  alt?: string;
  className?: string;
  fallbackHeight?: number;
}) {
  const hostRef = useRef<HTMLSpanElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const inViewRef = useRef(typeof IntersectionObserver === "undefined");
  const lastHeightRef = useRef<number | null>(null);
  const [phase, setPhase] = useState<GifPhase>(
    () => (typeof IntersectionObserver === "undefined" && (typeof document === "undefined" || !document.hidden) ? "loading" : "inactive"),
  );
  const active = phase !== "inactive";

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const sync = () => {
      const next = inViewRef.current && !document.hidden;
      if (!next) {
        const h = imgRef.current?.offsetHeight || el.offsetHeight;
        if (h > 0) lastHeightRef.current = h;
        setPhase("inactive");
      } else {
        setPhase((p) => (p === "inactive" ? "loading" : p));
      }
    };
    const stopIo = observeBox(el, (visible) => {
      inViewRef.current = visible;
      sync();
    });
    const stopVis = subscribeVis(sync);
    return () => {
      stopIo();
      stopVis();
    };
  }, []);

  useEffect(() => {
    setPhase((p) => (p === "loaded" ? "loading" : p));
  }, [src]);

  useEffect(() => {
    if (phase !== "loading") return;
    const img = imgRef.current;
    if (img && img.complete && img.naturalHeight > 0) {
      if (img.offsetHeight > 0) lastHeightRef.current = img.offsetHeight;
      setPhase("loaded");
    }
  }, [phase, src]);

  return (
    <span
      ref={hostRef}
      data-gif-active={active ? "1" : "0"}
      className="block w-full h-full"
      style={phase !== "loaded" ? { minHeight: lastHeightRef.current ?? fallbackHeight } : undefined}
    >
      {active ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          ref={imgRef}
          src={src}
          alt={alt}
          decoding="async"
          onLoad={(e) => {
            if (e.currentTarget.offsetHeight > 0) lastHeightRef.current = e.currentTarget.offsetHeight;
            setPhase("loaded");
          }}
          onError={() => setPhase("loaded")}
          className={cn("w-full h-auto object-cover", className)}
        />
      ) : null}
    </span>
  );
}

export function ChatGif({
  giphyId,
  control,
  className,
}: {
  giphyId: string;
  control?: string;
  className?: string;
}) {
  return (
    <a
      href={giphyUrl(giphyId)}
      target="_blank"
      rel="noreferrer"
      data-oi-control={control}
      className={cn("block overflow-hidden", className)}
    >
      <ViewportGif src={giphyDisplayUrl(giphyId)} alt="GIF" />
    </a>
  );
}
