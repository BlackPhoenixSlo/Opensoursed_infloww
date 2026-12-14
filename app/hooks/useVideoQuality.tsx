"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { subscribeToStorage } from "@/lib/storageSync";
import { releaseVideo } from "@/components/chat/VaultGifLoop";
import { isVideoQuality, lightboxBox, type VideoQuality, type VideoRendition } from "@/lib/videoQuality";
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

export function useQualityVideo(renditions: readonly VideoRendition[], opts?: { autoPlay?: boolean }) {
  const preferred = useVideoQuality();
  const [failures, setFailures] = useState<string[]>([]);
  const available = renditions.filter(({ src }) => !failures.includes(src));
  const low = available[0];
  const high = available.at(-1);
  const current = preferred === "low" ? low : high;
  const src = current?.src;
  const canSwitch = available.length > 1;

  const video = useRef<HTMLVideoElement | null>(null);
  const lastVideo = useRef<HTMLVideoElement | null>(null);
  const srcRef = useRef(src);
  srcRef.current = src;
  const pausedByHide = useRef(false);
  const resume = useRef<{ t: number; play: boolean } | null>(opts?.autoPlay ? { t: 0, play: true } : null);
  const ref = useCallback((el: HTMLVideoElement | null) => {
    video.current = el;
    if (el) lastVideo.current = el;
    if (!el || !src) return;
    // Ref cleanup runs before React swaps the source, while the old playhead is still readable.
    return () => {
      const t = el.currentTime;
      const play = !el.paused || pausedByHide.current;
      pausedByHide.current = false;
      if (el.readyState >= 1) resume.current = { t, play };
      else if (t > 0 || play) resume.current ??= { t, play };
      video.current = null;
    };
  }, [src]);
  useEffect(() => {
    const mounted = video.current ?? lastVideo.current;
    if (mounted && srcRef.current && !mounted.getAttribute("src")) {
      mounted.setAttribute("src", srcRef.current);
    }
    const onVis = () => {
      const el = video.current;
      if (!el) return;
      if (document.hidden) {
        if (!el.paused && !el.ended) {
          pausedByHide.current = true;
          el.pause();
        }
      } else if (pausedByHide.current) {
        pausedByHide.current = false;
        el.play().catch(() => {});
      }
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      document.removeEventListener("visibilitychange", onVis);
      if (lastVideo.current) releaseVideo(lastVideo.current);
    };
  }, []);
  const [aspect, setAspect] = useState<number | null>(null);
  const onLoadedMetadata = () => {
    const el = video.current;
    const saved = resume.current;
    resume.current = null;
    if (!el) return;
    if (el.videoWidth > 0 && el.videoHeight > 0) setAspect(el.videoWidth / el.videoHeight);
    if (!saved) return;
    if (saved.t > 0) el.currentTime = Number.isFinite(el.duration) ? Math.min(saved.t, el.duration) : saved.t;
    if (saved.play) {
      if (document.hidden) {
        pausedByHide.current = true;
        el.pause();
      } else {
        el.play().catch(() => {});
      }
    } else el.pause();
  };
  const onError = () => {
    if (src) setFailures((urls) => [...urls, src]);
  };
  return {
    videoProps: { ref, src, onLoadedMetadata, onError },
    failed: !src && renditions.length > 0,
    label: current?.label ?? "",
    alternateLabel: (preferred === "low" ? high : low)?.label ?? "",
    canSwitch,
    toggle: () => setVideoQuality(preferred === "low" ? "hd" : "low"),
    box: lightboxBox(aspect),
  };
}

export function VideoQualityButton({ label, alternateLabel, onToggle, className }: {
  label: string; alternateLabel: string; onToggle: () => void; className?: string;
}) {
  return (
    <button
      type="button"
      data-testid="video-quality"
      aria-label={`Switch to ${alternateLabel} quality`}
      title={`Playing ${label}. Click for ${alternateLabel}`}
      onClick={(e) => { e.stopPropagation(); onToggle(); }}
      className={cn(
        "absolute top-2 left-2 z-20 rounded-full border border-white/30 bg-black/65 hover:bg-black/85 px-2 py-0.5 text-[11px] font-semibold text-white",
        className,
      )}
    >
      {label}
    </button>
  );
}
