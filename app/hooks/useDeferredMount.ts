"use client";


import { useEffect, useState } from "react";

import { onIdle } from "@/lib/idle";

export function useDeferredMount(ms = 600, floorMs = 0): boolean {
  const [ready, setReady] = useState(() => ms <= 0 && floorMs <= 0);
  useEffect(() => {
    if (ready) return;
    if (floorMs <= 0) return onIdle(() => setReady(true), ms);
    let cancelIdle: (() => void) | null = null;
    const timer = setTimeout(() => {
      cancelIdle = onIdle(() => setReady(true), ms);
    }, floorMs);
    return () => {
      clearTimeout(timer);
      cancelIdle?.();
    };
  }, [ms, floorMs, ready]);
  return ready;
}
