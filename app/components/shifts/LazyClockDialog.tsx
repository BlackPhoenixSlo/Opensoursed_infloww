"use client";

import { lazyModule, useLazyModule } from "@/lib/lazyModule";

const clockDialogMod = lazyModule(() => import("./ClockDialog"));

export default function LazyClockDialog({ onClose }: { onClose: () => void }) {
  const mod = useLazyModule(clockDialogMod, true);
  if (!mod) return null;
  const Dialog = mod.default;
  return <Dialog onClose={onClose} />;
}
