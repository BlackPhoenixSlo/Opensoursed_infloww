"use client";

import { createElement, type ComponentProps } from "react";

import { useLazyModule } from "@/lib/lazyModule";
import type { MassMessageComposer } from "./MassMessageComposer";
import { massMessageComposerMod } from "./massMessageChunk";

export function LazyMassMessageComposer(props: ComponentProps<typeof MassMessageComposer>) {
  const mod = useLazyModule(massMessageComposerMod);
  if (!mod) return null;
  return createElement(mod.MassMessageComposer, props);
}
