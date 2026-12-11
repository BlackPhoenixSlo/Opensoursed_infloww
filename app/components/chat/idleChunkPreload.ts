"use client";

import { useEffect } from "react";

import { onIdle } from "@/lib/idle";
import { preloadQuietly, type LazyModule } from "@/lib/lazyModule";
import { chatSearchMod, emojiPopoverMod, fanDrawerMod, richTextEditorMod, vaultPickerMod } from "./chatChunks";
import { chatSurfaceMod } from "./LazyChatSurface";

export const IDLE_CHUNK_TIMEOUT_MS = 3000;

type Chunk = Pick<LazyModule<unknown>, "preload">;

const IDLE_CHUNKS: readonly Chunk[] = [chatSurfaceMod, vaultPickerMod, fanDrawerMod, chatSearchMod, emojiPopoverMod, richTextEditorMod];

export function useIdleChunkPreload(ready: boolean, chunks: readonly Chunk[] = IDLE_CHUNKS): void {
  useEffect(
    () => (ready ? onIdle(() => chunks.forEach(preloadQuietly), IDLE_CHUNK_TIMEOUT_MS) : undefined),
    [ready, chunks],
  );
}
