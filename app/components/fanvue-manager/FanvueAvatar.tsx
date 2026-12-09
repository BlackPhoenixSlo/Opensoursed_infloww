"use client";

import { useState } from "react";

import { cn } from "@/lib/utils";

export const initials = (name: string) =>
  name.trim().split(/\s+/).slice(0, 2).map((w) => w[0]?.toUpperCase() ?? "").join("");

export function FanvueAvatar(p: { src: string; name: string; className?: string }) {
  return <Avatar key={p.src} {...p} />;
}

function Avatar({ src, name, className }: { src: string; name: string; className?: string }) {
  const [broken, setBroken] = useState(false);
  if (!src || broken) {
    return (
      <span className={cn("grid shrink-0 place-items-center rounded-full bg-bg-elev-2 text-[12px] font-medium text-fg-dim", className)}>
        {initials(name)}
      </span>
    );
  }
  return <img src={src} alt="" onError={() => setBroken(true)} className={cn("shrink-0 rounded-full object-cover", className)} />;
}
