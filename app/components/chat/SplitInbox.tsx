"use client";

import type { ComponentProps } from "react";

import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import type { SplitInbox as SplitInboxDialogType, SplitInboxFan } from "./SplitInboxDialog";

export type { SplitInboxFan };

const splitInboxDialogMod = lazyModule(() => import("./SplitInboxDialog"));

export function SplitInbox(props: ComponentProps<typeof SplitInboxDialogType>) {
  const mod = useLazyModule(splitInboxDialogMod, props.open);
  if (!props.open || !mod) return null;
  return <mod.SplitInbox {...props} />;
}
