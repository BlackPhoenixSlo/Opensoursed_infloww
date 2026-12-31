"use client";

import { useEffect, useRef, useState } from "react";

import { lazyModule, preloadQuietly, useLazyModule } from "@/lib/lazyModule";

const perModelGridMod = lazyModule(() => import("@/components/stats/PerModelKpiGrid"));

export function preloadModelGrid(): void {
  preloadQuietly(perModelGridMod);
}

export interface DeferredModelGridProps {
  from: string | null;
  to: string | null;
  enabled?: boolean;
  deferUntilNear?: boolean;
  rootMargin?: string;
  onActive?: () => void;
}

export function DeferredModelGrid({
  from,
  to,
  enabled = true,
  deferUntilNear = false,
  rootMargin = "600px 0px",
  onActive,
}: DeferredModelGridProps) {
  const anchorRef = useRef<HTMLDivElement | null>(null);
  const [near, setNear] = useState(() => !deferUntilNear || typeof IntersectionObserver === "undefined");

  useEffect(() => {
    if (!deferUntilNear || near || typeof IntersectionObserver === "undefined") return;
    const el = anchorRef.current;
    if (!el) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setNear(true);
          io.disconnect();
        }
      },
      { rootMargin },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [deferUntilNear, near, rootMargin]);

  const active = enabled && near;
  const mod = useLazyModule(perModelGridMod, active);
  const Grid = mod?.default;

  useEffect(() => {
    if (active && !Grid) onActive?.();
  }, [active, Grid, onActive]);

  if (!active || !Grid) {
    return (
      <div
        ref={anchorRef}
        data-deferred-model-grid={active ? "loading" : "idle"}
        className="min-h-[240px]"
      />
    );
  }
  return <Grid from={from} to={to} />;
}
