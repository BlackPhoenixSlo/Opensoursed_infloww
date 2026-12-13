"use client";

import { useSyncExternalStore } from "react";

export const LG = "(min-width: 1024px)";
export const BELOW_LG = "(max-width: 1023px)";
export const PHONE = "(max-width: 767px)";

let mql: MediaQueryList | null = null;
const listeners = new Set<() => void>();
const notify = () => { for (const fn of [...listeners]) fn(); };

function subscribe(cb: () => void) {
  if (listeners.size === 0) {
    mql = window.matchMedia(LG);
    mql.addEventListener("change", notify);
  }
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
    if (listeners.size === 0 && mql) {
      mql.removeEventListener("change", notify);
      mql = null;
    }
  };
}

export function useIsDesktop(): boolean {
  return useSyncExternalStore(subscribe, () => window.matchMedia(LG).matches, () => false);
}
