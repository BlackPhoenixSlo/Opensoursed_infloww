"use client";

import { useIdleMode } from "@/hooks/useIdleMode";
import { lazyModule, useLazyModule } from "@/lib/lazyModule";

const idleOverlayModal = lazyModule(() => import("./IdleOverlayModal"));

export function IdleOverlay() {
  const idle = useIdleMode();
  const mod = useLazyModule(idleOverlayModal, idle);
  if (!idle || !mod) return null;
  return <mod.IdleOverlayModal />;
}
