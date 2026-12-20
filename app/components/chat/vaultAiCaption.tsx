"use client";

import { type VaultAiFields, type VaultMedia } from "@/lib/relay";
import { createStoredValue } from "@/lib/storageSync";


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
  lifted = false,
}: {
  caption: { text: string; tags: string[] };
  lifted?: boolean;
}) {
  return (
    <div
      aria-hidden
      className={`absolute inset-x-0 ${lifted ? "bottom-5" : "bottom-0"} h-1/2 pointer-events-none select-none`}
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

function captionStore(surface: CaptionSurface) {
  const def = surface === "manager";
  return createStoredValue<boolean>(
    `chatterly:vault-ai-caption:${surface}`,
    CAPTION_EVENT,
    def,
    (raw) => (raw === "1" ? true : raw === "0" ? false : def),
    (v) => (v ? "1" : "0"),
  );
}

const CAPTION_STORES: Record<CaptionSurface, ReturnType<typeof captionStore>> = {
  manager: captionStore("manager"),
  picker: captionStore("picker"),
};

export function useCaptionOverlay(surface: CaptionSurface): [boolean, (next: boolean) => void] {
  return CAPTION_STORES[surface].use();
}
