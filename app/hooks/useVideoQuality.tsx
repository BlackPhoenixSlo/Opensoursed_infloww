"use client";

import { useRef, useState, useSyncExternalStore } from "react";

import { subscribeToStorage } from "@/lib/storageSync";
import { isVideoQuality, lightboxBox, type VideoQuality } from "@/lib/videoQuality";
import { cn } from "@/lib/utils";

const STORAGE_KEY = "chatterly:video-quality";
const EVENT = "chatterly-video-quality-change";
const DEFAULT: VideoQuality = "low";

export function readVideoQuality(): VideoQuality {
  if (typeof window === "undefined") return DEFAULT;
  const raw = window.localStorage.getItem(STORAGE_KEY);
  return isVideoQuality(raw) ? raw : DEFAULT;
}

const subscribe = subscribeToStorage(EVENT);

export function setVideoQuality(next: VideoQuality): void {
  try {
    if (next === DEFAULT) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, next);
    window.dispatchEvent(new Event(EVENT));
  } catch { }
}

export function useVideoQuality(): VideoQuality {
  return useSyncExternalStore(subscribe, readVideoQuality, () => DEFAULT);
}

export function useQualityVideo(low: string | null, hd: string | null) {
  const quality = useVideoQuality();
  const ref = useRef<HTMLVideoElement | null>(null);
  const resume = useRef<{ t: number; play: boolean } | null>(null);
  const src = quality === "low" ? low || hd : hd || low;
  const canSwitch = !!low && !!hd && low !== hd;
  const toggle = () => {
    const el = ref.current;
    if (el && el.currentTime > 0) resume.current = { t: el.currentTime, play: !el.paused };
    setVideoQuality(quality === "low" ? "hd" : "low");
  };
  const [aspect, setAspect] = useState<number | null>(null);
  const onLoadedMetadata = () => {
    const el = ref.current;
    const r = resume.current;
    resume.current = null;
    if (el && el.videoWidth > 0 && el.videoHeight > 0) setAspect(el.videoWidth / el.videoHeight);
    if (!el || !r) return;
    el.currentTime = r.t;
    if (r.play) el.play().catch(() => { });
  };
  return { src, quality, canSwitch, ref, toggle, onLoadedMetadata, box: lightboxBox(aspect) };
}

export function VideoQualityButton({ quality, onToggle, className }: {
  quality: VideoQuality; onToggle: () => void; className?: string;
}) {
  const low = quality === "low";
  return (
    <button
      type="button"
      data-testid="video-quality"
      aria-label={low ? "Switch to HD quality" : "Switch to low quality"}
      title={low ? "Playing 240p (fast). Click for HD" : "Playing HD. Click for 240p (loads faster)"}
      onClick={(e) => { e.stopPropagation(); onToggle(); }}
      className={cn(
        "absolute top-2 left-2 z-20 rounded-full border border-white/30 bg-black/65 hover:bg-black/85 px-2 py-0.5 text-[11px] font-semibold text-white",
        className,
      )}
    >
      {low ? "240p" : "HD"}
    </button>
  );
}
