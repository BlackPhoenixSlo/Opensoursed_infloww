"use client";

import { useEffect } from "react";

import { enqueueIdleChunks } from "@/lib/idlePreload";
import { type LazyModule } from "@/lib/lazyModule";
import {
  chatSearchMod, chatSurfaceMod, emojiPopoverMod, fanDrawerMod, richTextEditorMod, vaultPickerMod,
} from "./chatChunks";

type Chunk = Pick<LazyModule<unknown>, "preload">;

export const IDLE_CHUNKS: readonly Chunk[] = [
  chatSurfaceMod,
  fanDrawerMod,
  vaultPickerMod,
  chatSearchMod,
  emojiPopoverMod,
  richTextEditorMod,
];

export function useIdleChunkPreload(ready: boolean, chunks: readonly Chunk[] = IDLE_CHUNKS): void {
  useEffect(
    () => (ready ? enqueueIdleChunks(chunks, 1) : undefined),
    [ready, chunks],
  );
}
