"use client";


import { useState } from "react";

import { Button } from "@/components/ui/primitives";
import { shareOrCopy } from "@/lib/nativeShell";

export function CopyButton({
  text, label = "Copy", doneLabel = "✓ Copied", holdMs = 1200, className, bare = false, title = text,
}: {
  text: string; label?: string; doneLabel?: string; holdMs?: number; className?: string; bare?: boolean; title?: string;
}) {
  const [done, setDone] = useState<"shared" | "copied" | null>(null);
  const onClick = async () => {
    if (done) return;
    try {
      const how = await shareOrCopy(text);
      if (!how) return;
      setDone(how);
      setTimeout(() => setDone(null), holdMs);
    } catch { }
  };
  const shown = done === "shared" ? "Shared" : done ? doneLabel : label;
  if (bare) return <button type="button" className={className} onClick={onClick} title={title}>{shown}</button>;
  return <Button size="sm" variant="ghost" className={className} onClick={onClick} title={title}>{shown}</Button>;
}
