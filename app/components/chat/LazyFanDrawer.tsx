"use client";

import { useEffect, useState, type ComponentProps } from "react";

import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import { MP, PINNED_INSIGHTS } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";
import type { FanDrawer } from "./FanDrawer";

const fanDrawerMod = lazyModule(() => import("./FanDrawer"));

export function LazyFanDrawer(props: ComponentProps<typeof FanDrawer>) {
  const { pinned } = props;
  const [painted, setPainted] = useState(!!pinned);
  useEffect(() => {
    if (painted) return;
    const id = requestAnimationFrame(() => setPainted(true));
    return () => cancelAnimationFrame(id);
  }, [painted]);
  const mod = useLazyModule(fanDrawerMod, painted);
  if (mod && painted) return <mod.FanDrawer {...props} />;
  if (!pinned) return null;
  return <aside aria-busy="true" className={cn(MP.panes.insights, PINNED_INSIGHTS)} />;
}
