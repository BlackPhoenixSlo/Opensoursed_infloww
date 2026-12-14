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

export function giphyDisplayUrl(giphyId: string): string {
  if (/^https?:\/\//i.test(giphyId)) return giphyId;
  return `https://media.giphy.com/media/${giphyId}/200w.gif`;
}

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
  const inViewRef = useRef(typeof IntersectionObserver === "undefined");
  const lastHeightRef = useRef<number | null>(null);
  const [active, setActive] = useState(
    () => typeof IntersectionObserver === "undefined" && (typeof document === "undefined" || !document.hidden),
  );

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const sync = () => {
      const next = inViewRef.current && !document.hidden;
      if (!next && el.offsetHeight > 0) lastHeightRef.current = el.offsetHeight;
      setActive(next);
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

  return (
    <span
      ref={hostRef}
      data-gif-active={active ? "1" : "0"}
      className="block w-full h-full"
      style={!active ? { minHeight: lastHeightRef.current ?? fallbackHeight } : undefined}
    >
      {active ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={src}
          alt={alt}
          decoding="async"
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
