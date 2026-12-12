"use client";

import { useEffect } from "react";

import { enqueueIdleChunks, IDLE_TIMEOUT_MS } from "@/lib/idlePreload";
import { type LazyModule } from "@/lib/lazyModule";
import {
  chatSearchMod, chatSurfaceMod, emojiPopoverMod, fanDrawerMod, richTextEditorMod, vaultPickerMod,
} from "./chatChunks";

export const IDLE_CHUNK_TIMEOUT_MS = IDLE_TIMEOUT_MS;

type Chunk = Pick<LazyModule<unknown>, "preload">;

const IDLE_CHUNKS: readonly Chunk[] = [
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
