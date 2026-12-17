"use client";

import { useCallback, useSyncExternalStore } from "react";

import { type VaultAiFields, type VaultMedia } from "@/lib/relay";


export function aiCaptionFor(
  m: VaultMedia & { _ai?: VaultAiFields },
): { text: string; tags: string[] } | null {
  const ai = m._ai;
  if (!ai) return null;
  const primary = m.type === "video" ? ai.video_description : ai.description;
  const text = (primary || ai.description || ai.video_description || "").trim();
  const tags = (Array.isArray(ai.tags) ? ai.tags : [])
    .map((t) => String(t).trim())
    .filter(Boolean)
    .slice(0, 4);
  if (!text && tags.length === 0) return null;
  return { text, tags };
}

export function VaultAiCaptionOverlay({
  caption,
}: {
  caption: { text: string; tags: string[] };
}) {
  return (
    <div
      aria-hidden
      className="absolute inset-x-0 bottom-0 h-1/2 pointer-events-none select-none"
    >
      {/* Plain gradient: backdrop-blur + mask per tile ran Chrome out of GPU memory (black boxes). */}
      <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/55 to-transparent" />
      <div className="absolute inset-x-0 bottom-0 flex flex-col gap-1 p-1.5">
        {caption.text && (
          <p className="text-white text-[10px] leading-snug line-clamp-2 [text-shadow:0_1px_2px_rgba(0,0,0,0.95)]">
            {caption.text}
          </p>
        )}
        {caption.tags.length > 0 && (
          <div className="flex flex-wrap gap-0.5">
            {caption.tags.map((t) => (
              <span
                key={t}
                className="px-1 py-px rounded-full bg-white/20 text-white/95 text-[8px] leading-tight"
              >
                {t}
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export type CaptionSurface = "manager" | "picker";

const CAPTION_EVENT = "chatterly-vault-caption-change";

function captionKey(surface: CaptionSurface): string {
  return `chatterly:vault-ai-caption:${surface}`;
}

function readCaptionOn(surface: CaptionSurface): boolean {
  const dflt = surface === "manager";
  if (typeof window === "undefined") return dflt;
  const raw = window.localStorage.getItem(captionKey(surface));
  if (raw === "1") return true;
  if (raw === "0") return false;
  return dflt;
}

const captionListeners: Record<CaptionSurface, Set<() => void>> = {
  manager: new Set(),
  picker: new Set(),
};
const captionValues: Partial<Record<CaptionSurface, boolean>> = {};
let captionListening = false;

function refreshCaptionSurface(surface: CaptionSurface) {
  const next = readCaptionOn(surface);
  if (captionValues[surface] === next) return;
  captionValues[surface] = next;
  captionListeners[surface].forEach((fn) => fn());
}

function onCaptionEvent() {
  refreshCaptionSurface("manager");
  refreshCaptionSurface("picker");
}

function onCaptionStorage(e: StorageEvent) {
  if (e.key == null || e.key === captionKey("manager")) refreshCaptionSurface("manager");
  if (e.key == null || e.key === captionKey("picker")) refreshCaptionSurface("picker");
}

function subscribeCaption(surface: CaptionSurface, fn: () => void): () => void {
  const set = captionListeners[surface];
  if (set.size === 0) captionValues[surface] = readCaptionOn(surface);
  set.add(fn);
  if (!captionListening && typeof window !== "undefined") {
    captionListening = true;
    window.addEventListener(CAPTION_EVENT, onCaptionEvent);
    window.addEventListener("storage", onCaptionStorage);
  }
  return () => {
    set.delete(fn);
    if (set.size === 0) delete captionValues[surface];
    if (captionListening && captionListeners.manager.size === 0 && captionListeners.picker.size === 0 && typeof window !== "undefined") {
      captionListening = false;
      window.removeEventListener(CAPTION_EVENT, onCaptionEvent);
      window.removeEventListener("storage", onCaptionStorage);
    }
  };
}

function snapshotCaption(surface: CaptionSurface): boolean {
  return captionValues[surface] ?? readCaptionOn(surface);
}

export function useCaptionOverlay(
  surface: CaptionSurface,
): [boolean, (next: boolean) => void] {
  const subscribe = useCallback((fn: () => void) => subscribeCaption(surface, fn), [surface]);
  const on = useSyncExternalStore(
    subscribe,
    () => snapshotCaption(surface),
    () => surface === "manager",
  );
  const update = useCallback((next: boolean) => {
    captionValues[surface] = next;
    try {
      window.localStorage.setItem(captionKey(surface), next ? "1" : "0");
      window.dispatchEvent(new Event(CAPTION_EVENT));
    } catch {
    }
    captionListeners[surface].forEach((fn) => fn());
  }, [surface]);
  return [on, update];
}
