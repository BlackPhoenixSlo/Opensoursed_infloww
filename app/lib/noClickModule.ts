import { useEffect, useRef } from "react";

import { dispatchDeployNotice } from "@/lib/deployNotice";
import { chunkKey, enqueueIdlePreload, type IdlePreloadTask } from "@/lib/idlePreload";
import { useLazyModuleState, type LazyModule } from "@/lib/lazyModule";
import { perfError, perfOpId } from "@/lib/perfLog";

export type NoClickModule = "idle_overlay" | "trial_expired" | "creator_flow" | "os_notify" | "alert_sounds"
  | "mass_sending_card";

export const NO_CLICK_IDLE_MS = 5_000;

const missed = new Set<NoClickModule>();

function miss(name: NoClickModule, raise = true): void {
  if (!missed.has(name)) {
    missed.add(name);
    perfError(perfOpId("chunk.miss"), "chunk.miss", { module: name });
  }
  if (raise) dispatchDeployNotice({ type: "stale", now: Date.now() });
}

export function loadNoClick<T>(m: LazyModule<T>, name: NoClickModule): Promise<T | undefined> {
  return m.preload().catch(() => {
    miss(name);
    return undefined;
  });
}

export function noClickWarmTask<T>(m: LazyModule<T>, name: NoClickModule): IdlePreloadTask {
  return { key: chunkKey(m, name), run: () => m.preload().catch(() => miss(name, false)) };
}

export function useNoClickModule<T>(
  m: LazyModule<T>, name: NoClickModule, want: boolean, warm = true, retryMs?: number,
): T | undefined {
  useEffect(() => (warm ? enqueueIdlePreload([noClickWarmTask(m, name)]) : undefined), [m, name, warm]);
  const { mod, failed, retry } = useLazyModuleState(m, want, false);
  const raised = useRef(false);
  useEffect(() => { if (!want) raised.current = false; }, [want]);
  useEffect(() => {
    if (!failed) return;
    if (!raised.current) miss(name);
    raised.current = true;
    if (retryMs === undefined) return;
    const t = setTimeout(retry, retryMs);
    return () => clearTimeout(t);
  }, [failed, name, retry, retryMs]);
  return mod;
}
