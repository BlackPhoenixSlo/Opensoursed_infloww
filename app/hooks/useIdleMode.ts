"use client";


import { useEffect, useState } from "react";
import { focusManager, useQueryClient } from "@tanstack/react-query";

import { eventBus } from "@/lib/events";
import { onUserInput } from "@/lib/idle";

export const IDLE_AFTER_MS = 10 * 60_000;

export function useIdleMode(): boolean {
  const qc = useQueryClient();
  const [idle, setIdle] = useState(false);

  useEffect(() => {
    let lastInput = Date.now();
    let paused = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const resume = () => {
      paused = false;
      focusManager.setFocused(undefined);
      eventBus.idle(false);
    };
    const arm = (wait: number) => {
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(() => {
        timer = null;
        if (paused) return;
        const remaining = IDLE_AFTER_MS - (Date.now() - lastInput);
        if (remaining > 0) {
          arm(remaining);
          return;
        }
        paused = true;
        eventBus.idle(true);
        focusManager.setFocused(false);
        setIdle(true);
      }, wait);
    };
    const onInput = () => {
      lastInput = Date.now();
      if (!paused) return;
      resume();
      setIdle(false);
      arm(IDLE_AFTER_MS);
      void qc.refetchQueries({ type: "active", stale: true });
    };
    arm(IDLE_AFTER_MS);
    const unlisten = onUserInput(onInput);
    return () => {
      if (timer !== null) clearTimeout(timer);
      unlisten();
      if (paused) resume();
    };
  }, [qc]);

  return idle;
}
