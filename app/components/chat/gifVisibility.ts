"use client";

const visListeners = new Set<() => void>();
const onVisChange = () => { for (const fn of [...visListeners]) fn(); };

export function subscribeVis(fn: () => void): () => void {
  if (visListeners.size === 0) document.addEventListener("visibilitychange", onVisChange);
  visListeners.add(fn);
  return () => {
    visListeners.delete(fn);
    if (visListeners.size === 0) document.removeEventListener("visibilitychange", onVisChange);
  };
}

export function createVisibilityObserver(opts?: { rootMargin?: string; fallbackVisible?: boolean }) {
  let sharedIo: IntersectionObserver | null = null;
  const callbacks = new Map<Element, (visible: boolean) => void>();
  const ioOpts = opts?.rootMargin ? { rootMargin: opts.rootMargin } : undefined;
  return (el: Element, cb: (visible: boolean) => void): (() => void) => {
    if (typeof IntersectionObserver === "undefined") {
      if (opts?.fallbackVisible) cb(true);
      return () => {};
    }
    if (!sharedIo) {
      sharedIo = new IntersectionObserver((entries) => {
        for (const e of entries) callbacks.get(e.target)?.(e.isIntersecting);
      }, ioOpts);
    }
    callbacks.set(el, cb);
    sharedIo.observe(el);
    return () => {
      callbacks.delete(el);
      sharedIo?.unobserve(el);
      if (callbacks.size === 0 && sharedIo) {
        sharedIo.disconnect();
        sharedIo = null;
      }
    };
  };
}
