"use client";


import { useEffect, useMemo, useRef } from "react";

import { useStableHandler } from "@/hooks/useStableHandler";

export const HOVER_WARM_MS = 120;

export function useHoverIntent(run: (() => void) | undefined) {
  const fire = useStableHandler(() => run?.());
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  return useMemo(() => ({
    enter: () => {
      clearTimeout(timer.current);
      timer.current = setTimeout(fire, HOVER_WARM_MS);
    },
    leave: () => clearTimeout(timer.current),
  }), [fire]);
}
