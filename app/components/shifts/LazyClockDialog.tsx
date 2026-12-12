"use client";

import { useLazyModule } from "@/lib/lazyModule";
import { clockDialogMod } from "@/components/shell/shellChunks";

export default function LazyClockDialog({ onClose }: { onClose: () => void }) {
  const mod = useLazyModule(clockDialogMod, true);
  if (!mod) return null;
  const Dialog = mod.default;
  return <Dialog onClose={onClose} />;
}
