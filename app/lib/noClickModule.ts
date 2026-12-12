import { useEffect } from "react";

import { dispatchDeployNotice } from "@/lib/deployNotice";
import { onIdle } from "@/lib/idle";
import { useLazyModuleState, type LazyModule } from "@/lib/lazyModule";
import { perfError, perfOpId } from "@/lib/perfLog";

export type NoClickModule = "idle_overlay" | "trial_expired" | "creator_flow" | "os_notify" | "alert_sounds";

export const NO_CLICK_IDLE_MS = 5_000;

const missed = new Set<NoClickModule>();

function miss(name: NoClickModule): void {
  if (missed.has(name)) return;
  missed.add(name);
  perfError(perfOpId("chunk.miss"), "chunk.miss", { module: name });
  dispatchDeployNotice({ type: "stale", now: Date.now() });
}

export function loadNoClick<T>(m: LazyModule<T>, name: NoClickModule): Promise<T | undefined> {
  return m.preload().catch(() => {
    miss(name);
    return undefined;
  });
}

export function useNoClickModule<T>(m: LazyModule<T>, name: NoClickModule, want: boolean, warm = true): T | undefined {
  useEffect(() => (warm ? onIdle(() => void loadNoClick(m, name), NO_CLICK_IDLE_MS) : undefined), [m, name, warm]);
  const { mod, failed } = useLazyModuleState(m, want, false);
  useEffect(() => { if (failed) miss(name); }, [failed, name]);
  return mod;
}
