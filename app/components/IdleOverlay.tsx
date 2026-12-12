"use client";

import { useIdleMode } from "@/hooks/useIdleMode";
import { lazyModule } from "@/lib/lazyModule";
import { useNoClickModule } from "@/lib/noClickModule";

const idleOverlayModal = lazyModule(() => import("./IdleOverlayModal"));

export function IdleOverlay() {
  const idle = useIdleMode();
  const mod = useNoClickModule(idleOverlayModal, "idle_overlay", idle);
  if (!idle || !mod) return null;
  return <mod.IdleOverlayModal />;
}
